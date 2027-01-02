from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class DigestionType(str, Enum):
    FOUR_ACID = "4_acid"
    AQUA_REGIA = "aqua_regia"
    FIRE_ASSAY = "fire_assay"
    FUSION = "fusion"  # Flux unspecified in the report
    LITHIUM_BORATE_FUSION = "lithium_borate_fusion"
    SODIUM_PEROXIDE_FUSION = "sodium_peroxide_fusion"
    LEACH = "partial_leach"
    NOT_STATED = "not_stated"
    NONE = "none"  # e.g., pXRF or whole-rock XRF


class InstrumentType(str, Enum):
    NOT_STATED = "not_stated"
    ICP_MS = "ICP-MS"
    ICP_OES = "ICP-OES"
    AAS = "AAS"
    XRF = "XRF"
    PXRF = "pXRF"
    TITRATION = "Titration"
    GRAVIMETRIC = "Gravimetric"


class AnalyticalMethod(BaseModel):
    method_code: str = Field(..., min_length=1, description="Lab-specific method code (e.g., 'ME-MS61').")
    lab_name: str = Field(..., min_length=1, description="Laboratory name (e.g., 'ALS', 'SGS').")
    digestion_type: DigestionType
    instrument: InstrumentType
    rank_priority: int = Field(
        default=100,
        ge=1,
        description="Lower number = higher priority when resolving duplicate element assays."
    )
    is_near_total: Optional[bool] = Field(
        default=None,
        description="True for 4-acid or fusion digests; False for partial digests like aqua regia. Empty when nobody has said."
    )
