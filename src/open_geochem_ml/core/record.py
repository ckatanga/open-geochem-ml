"""
The assay evidence record: a folder that any program can read without this package.

results.parquet holds what the laboratory reported, one row per cell, and never a judgement.
decisions.parquet and states.parquet hold what a policy made of it. SPEC.md describes both.
"""

import hashlib
import json
from enum import Enum
from pathlib import Path
from typing import Optional

import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from open_geochem_ml.core.results import AssayQualifier, ConcentrationUnit, ResultStatus

SPEC_VERSION = "0.2"
MANIFEST = "manifest.json"
REQUIRED_TABLES = ("results", "samples", "batch_links", "decisions", "states", "qc")


class SampleRole(str, Enum):
    ROUTINE = "routine"
    CRM = "crm"
    BLANK = "blank"
    FIELD_DUPLICATE = "field_duplicate"
    PULP_DUPLICATE = "pulp_duplicate"
    UNKNOWN = "unknown"  # the lab reported a sample that nobody described


class ResultRecord(BaseModel):
    """One lab cell. This model is the specification of a row in results.parquet."""

    model_config = ConfigDict(extra="forbid", use_enum_values=True)

    result_id: str = Field(min_length=1, description="Unique in the record. Decisions point to it.")
    sample_id: str = Field(min_length=1, description="Sample key in this record. For ALS, als_rows retains the printed label and any reviewed link.")
    sample_role: SampleRole = Field(description="What the sample is for.")
    batch_id: str = Field(min_length=1, description="Lab job or certificate number.")
    analyte: str = Field(min_length=1, description="Element, oxide or fraction. Acid-soluble copper is CuAS, never Cu.")
    method_code: str = Field(min_length=1, description="Lab method code as reported.")
    repeat_no: Optional[int] = Field(None, ge=1, description="1 for the first result, 2 and up for repeats in a batch.")
    raw_value: str = Field(description="The cell exactly as delivered, without surrounding spaces.")
    raw_unit: ConcentrationUnit = Field(description="Unit the laboratory reported in.")
    status: ResultStatus = Field(description="Whether the cell holds a result.")
    qualifier: Optional[AssayQualifier] = Field(None, description="'<' and '>' make value_ppm a limit, not a measurement.")
    value_ppm: Optional[float] = Field(None, ge=0, description="The number in ppm. Empty unless status is 'reported'.")
    lower_limit_ppm: Optional[float] = Field(None, ge=0, description="Recommended. Lower detection limit the lab stated for this result.")
    code_meaning: Optional[str] = Field(None, description="What the file says a lab code means, when it says so.")
    lab_name: Optional[str] = Field(None, description="Recommended.")
    digestion: Optional[str] = Field(None, description="Recommended. Needed to tell partial from total.")
    instrument: Optional[str] = Field(None, description="Recommended.")
    near_total: Optional[bool] = Field(None, description="Recommended. False for partial digests and leaches.")
    source_file: Optional[str] = Field(None, description="Recommended. File the laboratory delivered.")
    source_sha256: Optional[str] = Field(None, pattern="^[0-9a-f]{64}$", description="Recommended. Hash of that file.")
    source_row: Optional[int] = Field(None, ge=1, description="Recommended. Line or row in the file. In a CSV the header is line 1.")
    source_column: Optional[str] = Field(None, description="Recommended. Column header in a CSV, or 'Sheet!K' in a workbook.")


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_record(folder: Path, tables: dict[str, pd.DataFrame], about: dict) -> Path:
    """Write the tables and a manifest that fingerprints each of them."""
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for name, table in tables.items():
        path = folder / f"{name}.parquet"
        table.to_parquet(path, index=False)
        files[path.name] = {"rows": len(table), "sha256": sha256(path)}
    manifest = {"spec": "assay-evidence", "spec_version": SPEC_VERSION, **about, "files": files}
    path = folder / MANIFEST
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return path


def read_record(folder: Path) -> tuple[dict, dict[str, pd.DataFrame]]:
    manifest = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))
    # Names come from a file somebody else may have written, so stay inside the folder.
    names = [n for n in manifest.get("files", {}) if Path(n).name == n and n.endswith(".parquet") and (folder / n).exists()]
    return manifest, {n.removesuffix(".parquet"): pd.read_parquet(folder / n) for n in names}
