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
BLANK_DL_MULTIPLE = 5.0
MAX_RELATIVE_DIFFERENCE = {QAQCType.FIELD_DUPLICATE: 0.30, QAQCType.PULP_DUPLICATE: 0.10}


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
    lower_dl: Optional[float] = Field(None, gt=0.0, description="Detection limit, used for blanks.")
    tolerance: Optional[float] = Field(
        None,
        gt=0.0,
        description="Overrides the default: max |z| for CRMs, max value for blanks, "
        "max relative difference for duplicates.",
    )

    z_score: Optional[float] = Field(None, description="(measured - expected) / expected_sd")
    pass_flag: Optional[bool] = Field(None, description="None means the result could not be judged.")
    analyzed_date: Optional[date] = None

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
        elif self.qaqc_type == QAQCType.BLANK:
            limit = self.tolerance
            if limit is None and self.lower_dl is not None:
                limit = BLANK_DL_MULTIPLE * self.lower_dl
            if limit is not None:
                self.pass_flag = self.measured_val <= limit
        else:
            mean = (self.measured_val + self.expected_val) / 2
            gap = abs(self.measured_val - self.expected_val) / mean if mean else 0.0
            self.pass_flag = gap <= (self.tolerance or MAX_RELATIVE_DIFFERENCE[self.qaqc_type])
        return self
