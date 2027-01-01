from datetime import date
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, model_validator


class SampleType(str, Enum):
    CORE = "drill_core"
    RC_CHIPS = "rc_chips"
    SOIL = "soil"
    ROCK_CHIP = "rock_chip"
    STREAM_SEDIMENT = "stream_sediment"
    CHANNEL = "channel"
    PROCESS = "process"  # slag, tailings, concentrate or plant samples, which need no coordinates
    CRM = "crm"
    BLANK = "blank"
    DUPLICATE = "duplicate"
    PULP_DUPLICATE = "pulp_duplicate"


QC_SAMPLE_TYPES = frozenset(
    {SampleType.CRM, SampleType.BLANK, SampleType.DUPLICATE, SampleType.PULP_DUPLICATE}
)


class Sample(BaseModel):
    sample_id: str = Field(..., min_length=1, description="Unique sample identifier.")
    project_id: str = Field(..., min_length=1, description="Exploration project or tenement code.")
    sample_type: SampleType

    # Spatial coordinates (standardized to EPSG:4326)
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0, description="WGS84 latitude.")
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0, description="WGS84 longitude.")
    elevation_m: Optional[float] = Field(None, description="Elevation in meters above sea level.")

    # Drilling interval fields (optional for surface samples)
    hole_id: Optional[str] = Field(None, description="Drill hole ID if subsurface.")
    from_m: Optional[float] = Field(None, ge=0.0, description="Interval start depth (m).")
    to_m: Optional[float] = Field(None, gt=0.0, description="Interval end depth (m).")

    # Quality-control links
    crm_id: Optional[str] = Field(None, description="Reference material ID, for sample_type 'crm'.")
    parent_sample_id: Optional[str] = Field(
        None, description="Original sample, for sample_type 'duplicate' or 'pulp_duplicate'."
    )

    # Geological context
    lithology_code: Optional[str] = Field(None, description="Standardized rock/lithology code.")
    alteration_code: Optional[str] = Field(None, description="Dominant alteration assemblage.")
    sampled_date: Optional[date] = None

    @model_validator(mode="after")
    def validate_drill_interval(self) -> "Sample":
        if self.sample_type not in {*QC_SAMPLE_TYPES, SampleType.PROCESS} and (self.latitude is None or self.longitude is None):
            raise ValueError("'latitude' and 'longitude' are required for geological samples.")
        if self.from_m is not None or self.to_m is not None:
            if self.from_m is None or self.to_m is None:
                raise ValueError("Both 'from_m' and 'to_m' must be provided for drill intervals.")
            if self.to_m <= self.from_m:
                raise ValueError(f"'to_m' ({self.to_m}) must be greater than 'from_m' ({self.from_m}).")
            if not self.hole_id:
                raise ValueError("'hole_id' is required when depth intervals are specified.")
        if self.sample_type == SampleType.CRM and not self.crm_id:
            raise ValueError("'crm_id' is required when sample_type is 'crm'.")
        if self.sample_type in (SampleType.DUPLICATE, SampleType.PULP_DUPLICATE):
            if not self.parent_sample_id:
                raise ValueError("'parent_sample_id' is required for duplicate samples.")
        return self
