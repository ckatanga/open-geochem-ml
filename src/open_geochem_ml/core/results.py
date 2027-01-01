from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class AssayQualifier(str, Enum):
    EXACT = "="
    BELOW_DL = "<"
    ABOVE_DL = ">"


class ConcentrationUnit(str, Enum):
    PPM = "ppm"
    PPB = "ppb"
    WT_PCT = "wt%"
    G_PER_T = "g/t"
    MG_PER_KG = "mg/kg"


class AssayRaw(BaseModel):
    assay_id: str = Field(..., min_length=1, description="Unique assay record ID.")
    sample_id: str = Field(..., min_length=1, description="Foreign key to samples.sample_id.")
    batch_id: str = Field(..., min_length=1, description="Lab batch or certificate identifier.")
    method_code: str = Field(..., min_length=1, description="Foreign key to methods.method_code.")

    element: str = Field(..., min_length=1, max_length=6, description="Element or oxide symbol.")
    raw_value: str = Field(..., description="Exact unmodified string from the lab certificate.")
    raw_unit: Optional[ConcentrationUnit] = Field(None, description="Unit of raw_value as reported.")
    numeric_value: float = Field(..., ge=0.0, description="Parsed value in 'unit'.")
    qualifier: AssayQualifier = AssayQualifier.EXACT
    unit: ConcentrationUnit
    repeat_no: int = Field(1, ge=1, description="1 for the first result, 2+ for repeats in a file.")

    source_file: Optional[str] = Field(None, description="Name of the file the lab delivered.")
    source_sha256: Optional[str] = Field(None, description="Hash of that file, so the cell can be proven.")
    source_row: Optional[int] = Field(None, ge=1, description="Line in the file. The header is line 1.")
    source_column: Optional[str] = Field(None, description="Column header exactly as delivered.")

    lower_dl: Optional[float] = Field(None, ge=0.0, description="Lower detection limit in 'unit'.")
    upper_dl: Optional[float] = Field(None, gt=0.0, description="Upper detection limit in 'unit'.")

    @field_validator("element")
    @classmethod
    def normalize_element(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def validate_detection_limits(self) -> "AssayRaw":
        if self.raw_unit is None:
            self.raw_unit = self.unit
        if self.lower_dl is not None and self.upper_dl is not None:
            if self.upper_dl <= self.lower_dl:
                raise ValueError(
                    f"'upper_dl' ({self.upper_dl}) must exceed 'lower_dl' ({self.lower_dl})."
                )
        if self.qualifier == AssayQualifier.BELOW_DL and self.lower_dl is not None:
            if self.numeric_value > self.lower_dl:
                raise ValueError("Below-DL numeric value cannot exceed lower_dl.")
        return self


class ResultStatus(str, Enum):
    REPORTED = "reported"  # the lab gave a number or a limit
    NOT_REPORTED = "not_reported"  # a blank cell or a lab code such as NSS
    UNREADABLE = "unreadable"  # text that cannot be read as a result without guessing


class Unmeasured(BaseModel):
    """A cell with no usable number. It is evidence too: 'insufficient sample' is not 'never assayed'."""

    assay_id: str = Field(..., min_length=1)
    sample_id: str = Field(..., min_length=1)
    batch_id: str = Field(..., min_length=1)
    method_code: str = Field(..., min_length=1)
    element: str = Field(..., min_length=1, max_length=6)
    raw_value: str
    raw_unit: ConcentrationUnit
    status: ResultStatus
    code_meaning: Optional[str] = Field(None, description="What the file says this code means.")
    source_file: Optional[str] = None
    source_sha256: Optional[str] = None
    source_row: Optional[int] = Field(None, ge=1)
    source_column: Optional[str] = None
