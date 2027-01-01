import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from open_geochem_ml.core.results import (
    AssayQualifier,
    AssayRaw,
    ConcentrationUnit,
    ResultStatus,
    Unmeasured,
)
from open_geochem_ml.core.units import convert_to_ppm, parse_header

# Optional qualifier (< or >), then a number. '.005' is accepted.
VALUE_PATTERN = re.compile(r"^\s*([<>]?)\s*((?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*$")

# Standard lab codes for missing or unassayed intervals
MISSING_CODES = {"", "-", "--", "na", "n/a", "nss", "is", "i.s.", "snr", "lnr", "l.n.r.", "null"}


@dataclass
class ParseResult:
    records: list[AssayRaw] = field(default_factory=list)
    unmeasured: list[Unmeasured] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_missing: int = 0
    ignored_columns: list[str] = field(default_factory=list)
    missing_unit_columns: list[str] = field(default_factory=list)
    repeats: int = 0


def parse_raw_value(raw_str: str) -> Optional[tuple[AssayQualifier, float]]:
    """
    Parse a raw lab string like '<0.01' or '>10000' into (AssayQualifier, float).
    Returns None if the cell represents a missing or unassayed value.
    """
    cleaned = raw_str.strip()
    if cleaned.lower() in MISSING_CODES:
        return None

    match = VALUE_PATTERN.match(cleaned)
    if not match:
        hint = ""
        if cleaned.startswith("-"):
            hint = " Negative values often mean below detection. Rewrite them as '<value'."
        elif "," in cleaned:
            hint = " Remove thousands separators, or use a decimal point."
        raise ValueError(f"Unparseable assay value: '{raw_str}'.{hint}")

    qual_str, num_str = match.groups()
    qualifier = AssayQualifier(qual_str) if qual_str else AssayQualifier.EXACT
    return qualifier, float(num_str)


def parse_lab_csv(
    csv_path: str | Path,
    batch_id: str,
    method_code: str,
    sample_id_col: str = "SampleID",
    normalize_to_ppm: bool = True,
) -> ParseResult:
    """
    Read a wide-format geochemical lab CSV and return validated AssayRaw records.

    A method named in the column header ('Au-AA23 Au ppm') overrides method_code.
    Columns that are not assays are listed in ignored_columns. Analytes without a unit
    are listed in missing_unit_columns and are not loaded. Every other cell ends up in records or in
    unmeasured, with the file hash, line and column it came from.
    """
    result = ParseResult()
    path = Path(csv_path)
    seen: Counter[tuple[str, str, str]] = Counter()

    content = path.read_bytes()
    digest = hashlib.sha256(content).hexdigest()
    with io.StringIO(content.decode("utf-8-sig"), newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or sample_id_col not in reader.fieldnames:
            raise ValueError(f"Required sample ID column '{sample_id_col}' not found in {path.name}")
        duplicated = [c for c, n in Counter(reader.fieldnames).items() if n > 1]
        if duplicated:
            raise ValueError(f"Duplicate column names in {path.name}: {duplicated}")

        assay_columns: dict[str, tuple[str, ConcentrationUnit, str]] = {}
        for col in reader.fieldnames:
            if col == sample_id_col:
                continue
            header = parse_header(col)
            if header is None:
                result.ignored_columns.append(col)
            elif header[1] is None:
                result.missing_unit_columns.append(col)
            else:
                assay_columns[col] = (header[0], header[1], header[2] or method_code)

        for row in reader:
            row_idx = reader.line_num
            sample_id = (row.get(sample_id_col) or "").strip()
            if not sample_id:
                result.errors.append(f"Row {row_idx}: Missing {sample_id_col}")
                continue

            for col, (element, orig_unit, method) in assay_columns.items():
                raw_val = row.get(col) or ""
                source = dict(source_file=path.name, source_sha256=digest, source_row=row_idx, source_column=col)

                def keep(status: ResultStatus, text=raw_val, src=source, sid=sample_id, el=element, m=method, u=orig_unit) -> None:
                    cell = f"{src['source_row']}:{src['source_column']}"
                    result.unmeasured.append(Unmeasured(
                        assay_id="|".join([batch_id, sid, el, m, f"cell {cell}"]), sample_id=sid, batch_id=batch_id,
                        method_code=m, element=el, raw_value=text.strip(), raw_unit=u, status=status, **src,
                    ))

                try:
                    parsed = parse_raw_value(raw_val)
                    if parsed is None:
                        result.skipped_missing += 1
                        keep(ResultStatus.NOT_REPORTED)
                        continue

                    qualifier, num_val = parsed
                    out_unit = orig_unit
                    if normalize_to_ppm:
                        num_val = convert_to_ppm(num_val, orig_unit)
                        out_unit = ConcentrationUnit.PPM

                    # Repeats in one file are separate results, never overwrites.
                    key = (sample_id, element, method)
                    seen[key] += 1
                    repeat = seen[key]
                    result.repeats += repeat > 1

                    result.records.append(
                        AssayRaw(
                            assay_id="|".join([batch_id, sample_id, element, method, str(repeat)]),
                            sample_id=sample_id,
                            batch_id=batch_id,
                            method_code=method,
                            element=element,
                            raw_value=raw_val.strip(),
                            raw_unit=orig_unit,
                            numeric_value=num_val,
                            qualifier=qualifier,
                            unit=out_unit,
                            repeat_no=repeat,
                            **source,
                            lower_dl=num_val if qualifier == AssayQualifier.BELOW_DL else None,
                            upper_dl=num_val if qualifier == AssayQualifier.ABOVE_DL else None,
                        )
                    )
                except ValueError as exc:
                    keep(ResultStatus.UNREADABLE)
                    result.errors.append(f"Row {row_idx} ({sample_id}, {col}='{raw_val}'): {exc}")

    return result
