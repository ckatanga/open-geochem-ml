"""
A policy is every judgement the pipeline makes, in one named and versioned object.

Reasonable geologists disagree about these numbers, so none of them lives in core. Each decision
records the policy that made it, and the same evidence with the same policy gives the same answer.
"""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from open_geochem_ml.policies import qaqc
from open_geochem_ml.policies.qaqc import QAQCType


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field("default", min_length=1)
    version: str = Field("1.1", min_length=1)
    description: str = "Starting values. A geologist should review them for each project."

    crm_max_z: float = Field(qaqc.MAX_CRM_Z, gt=0, description="A standard fails beyond this many certified SD.")
    crm_warning_z: float = Field(qaqc.CRM_WARNING_Z, gt=0, description="A passing standard is flagged beyond this many SD.")
    blank_dl_multiple: float = Field(qaqc.BLANK_DL_MULTIPLE, gt=0, description="Blank limit in detection limits, when no limit is loaded.")
    pulp_duplicate_limit: float = Field(qaqc.MAX_RELATIVE_DIFFERENCE[QAQCType.PULP_DUPLICATE], gt=0, description="Relative difference.")
    field_duplicate_limit: float = Field(qaqc.MAX_RELATIVE_DIFFERENCE[QAQCType.FIELD_DUPLICATE], gt=0, description="Relative difference.")
    duplicate_dl_allowance: float = Field(qaqc.DUPLICATE_DL_ALLOWANCE, ge=0, description="Extra allowance, in detection limits.")
    duplicate_required_share: float = Field(qaqc.REQUIRED_SHARE, gt=0, le=1, description="Share of pairs that must pass.")
    duplicate_min_pairs: int = Field(qaqc.MIN_DUPLICATE_PAIRS, ge=1, description="Fewer pairs than this cannot fail a batch.")
    bound_tolerance: float = Field(0.10, ge=0, lt=1, description="A value this far past a '<' or '>' limit is still noise.")
    mill_tungsten_ppm: float = Field(50.0, gt=0, description="Tungsten at or above this flags cobalt for possible grinding-bowl wear.")
    failed_batches: Literal["exclude", "require-pass", "warn"] = "exclude"
    conflicts: Literal["exclude", "warn"] = "exclude"

    @property
    def duplicate_limits(self) -> dict[QAQCType, float]:
        return {QAQCType.PULP_DUPLICATE: self.pulp_duplicate_limit, QAQCType.FIELD_DUPLICATE: self.field_duplicate_limit}

    @property
    def sha256(self) -> str:
        """Fingerprint of the rules alone, so renaming a policy cannot hide a change in it."""
        rules = self.model_dump(mode="json", exclude={"id", "version", "description"})
        return hashlib.sha256(json.dumps(rules, sort_keys=True).encode()).hexdigest()

    @property
    def name(self) -> str:
        return f"{self.id}@{self.version}"

    def record(self) -> dict:
        return {**self.model_dump(mode="json"), "sha256": self.sha256}

    def with_changes(self, **changes: object) -> "Policy":
        """A copy with some rules changed. It gets a new ID, because it is a different policy."""
        new = Policy(**{**self.model_dump(), **{k: v for k, v in changes.items() if v is not None}})
        return new if new.sha256 == self.sha256 else new.model_copy(update={"id": f"{self.id}+{new.sha256[:8]}"})

    @classmethod
    def from_file(cls, path: str | Path) -> "Policy":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        data.pop("sha256", None)
        if not data.get("id") or not data.get("version"):
            raise ValueError("A policy file needs its own 'id' and 'version'.")
        policy = cls(**data)
        if policy.id == DEFAULT.id and policy.sha256 != DEFAULT.sha256:
            raise ValueError(f"The name '{DEFAULT.id}' belongs to the built-in policy. Give a changed policy its own 'id'.")
        return policy


DEFAULT = Policy()
