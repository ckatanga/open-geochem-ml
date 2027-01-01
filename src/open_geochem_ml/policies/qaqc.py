from datetime import date
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_validator


class QAQCType(str, Enum):
    CRM = "crm"
    BLANK = "blank"
    FIELD_DUPLICATE = "field_duplicate"
    PULP_DUPLICATE = "pulp_duplicate"


# Default limits. They are starting points: set limits that suit the element, grade and lab.
MAX_CRM_Z = 3.0
CRM_WARNING_Z = 2.0  # a CRM beyond 2 SD still passes, but is flagged so drift shows early
BLANK_DL_MULTIPLE = 5.0
MAX_RELATIVE_DIFFERENCE = {QAQCType.FIELD_DUPLICATE: 0.30, QAQCType.PULP_DUPLICATE: 0.10}
# Near the detection limit a lab cannot tell 2 ppm from 4 ppm, so a flat relative limit fails
# good pairs there. Duplicates may also differ by this many detection limits, when one is known.
DUPLICATE_DL_ALLOWANCE = 2.0
# Duplicates are judged as a set. One poor pair says more about the rock than about the batch.
REQUIRED_SHARE = 0.90
MIN_DUPLICATE_PAIRS = 10


class CRMCertificate(BaseModel):
    """Certified value for one element of a reference material, in ppm."""

    crm_id: str = Field(..., min_length=1)
    element: str = Field(..., min_length=1, max_length=6)
    certified_ppm: float = Field(..., gt=0.0)
    sd_ppm: float = Field(..., gt=0.0)
    method_code: Optional[str] = Field(None, description="Limit the certificate to one method.")


class BlankLimit(BaseModel):
    """Highest acceptable value in a blank, in ppm."""

    element: str = Field(..., min_length=1, max_length=6)
    max_ppm: float = Field(..., gt=0.0)
    method_code: Optional[str] = Field(None, description="Limit the rule to one method.")


class QAQCBatch(BaseModel):
    batch_id: str = Field(..., min_length=1, description="Lab batch identifier.")
    lab_job_id: str = Field(..., min_length=1, description="Laboratory certificate/job number.")
    qaqc_type: QAQCType
    element: str = Field(..., min_length=1, max_length=6)
    method_code: Optional[str] = None
    sample_id: Optional[str] = Field(None, description="QC sample that produced the result.")

    crm_id: Optional[str] = Field(None, description="Standard ID, required for CRMs.")
    expected_val: float = Field(..., ge=0.0, description="Certified or original value. 0 for blanks.")
    expected_sd: Optional[float] = Field(None, gt=0.0, description="Certified standard deviation.")
    measured_val: float = Field(..., ge=0.0, description="Lab-reported value.")
    lower_dl: Optional[float] = Field(
        None, gt=0.0, description="Detection limit, used for blanks and to relax duplicates near it."
    )
    tolerance: Optional[float] = Field(
        None,
        gt=0.0,
        description="Overrides the default: max |z| for CRMs, max value for blanks, "
        "max relative difference for duplicates.",
    )

    z_score: Optional[float] = Field(None, description="(measured - expected) / expected_sd")
    pass_flag: Optional[bool] = Field(None, description="None means the result could not be judged.")
    warn_flag: Optional[bool] = Field(
        None, description="CRMs only: True when the result passed but lies beyond 2 SD."
    )
    analyzed_date: Optional[date] = None
    result_id: Optional[str] = Field(None, description="The lab result that was judged.")
    warning_z: float = Field(CRM_WARNING_Z, gt=0.0)
    dl_allowance: float = Field(DUPLICATE_DL_ALLOWANCE, ge=0.0)

    @model_validator(mode="after")
    def compute_qaqc_metrics(self) -> "QAQCBatch":
        if self.qaqc_type == QAQCType.CRM and not self.crm_id:
            raise ValueError("'crm_id' is required when qaqc_type is 'crm'.")
        if self.z_score is None and self.expected_sd is not None:
            self.z_score = round((self.measured_val - self.expected_val) / self.expected_sd, 3)
        if self.pass_flag is not None:
            return self

        if self.qaqc_type == QAQCType.CRM:
            if self.z_score is not None:
                self.pass_flag = abs(self.z_score) <= (self.tolerance or MAX_CRM_Z)
                self.warn_flag = self.pass_flag and abs(self.z_score) > self.warning_z
        elif self.qaqc_type == QAQCType.BLANK:
            limit = self.tolerance
            if limit is None and self.lower_dl is not None:
                limit = BLANK_DL_MULTIPLE * self.lower_dl
            if limit is not None:
                self.pass_flag = self.measured_val <= limit
        else:
            self.pass_flag = abs(self.measured_val - self.expected_val) <= self.duplicate_allowance()
        return self

    def duplicate_allowance(self) -> float:
        """
        Largest acceptable gap between a duplicate and its original, in ppm.

        The relative limit applies to the pair's mean grade. With a known detection limit, a
        fixed allowance of dl_allowance detection limits is added, so the limit
        loosens near detection and tends to the relative limit at higher grades. This follows
        the linear error model of Thompson and Howarth: sd = s0 + k * grade.
        """
        relative = self.tolerance or MAX_RELATIVE_DIFFERENCE[self.qaqc_type]
        mean = (self.measured_val + self.expected_val) / 2
        floor = self.dl_allowance * self.lower_dl if self.lower_dl else 0.0
        return relative * mean + floor
