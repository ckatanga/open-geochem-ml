"""ALS multi-row certificates. A printed label identifies a submission only in its source context."""

import csv
import hashlib
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import quote

import pandas as pd

from open_geochem_ml.core.lab_csv import ParseResult, parse_raw_value
from open_geochem_ml.core.results import AssayQualifier, AssayRaw, ResultStatus, Unmeasured
from open_geochem_ml.core.samples import QC_SAMPLE_TYPES
from open_geochem_ml.core.units import convert_to_ppm, parse_analyte, parse_unit

# The fields up to source_label bind the review to a specific file, row and job.
KEY = ["batch_id", "kind", "source_sha256", "source_row", "source_label"]
FIELDS = [*KEY, "sample_id", "relation", "reference"]
PREFIX = "ALS:"
NON_ASSAY = {"PASS2MM", "PASS75UM", "TOTAL"}
JOB = re.compile(r"([A-Za-z0-9._]+)\s*-\s*(Finalized|Finalised|QC)", re.I)


@dataclass
class ALSImport(ParseResult):
    links: list[dict] = field(default_factory=list)

    def write_template(self, path: Path) -> None:
        """Never overwrite a review. Empty response fields leave the row unlinked."""
        with path.open("x", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            for row in self.links:
                writer.writerow({k: row[k] for k in KEY})


def _column(index: int) -> str:
    letters = ""
    while index:
        index, pos = divmod(index - 1, 26)
        letters = chr(65 + pos) + letters
    return PREFIX + letters


def _layout(path: Path, batch_id: Optional[str]):
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows = []
    try:
        for row in reader:
            rows.append((reader.line_num, [s.strip() for s in row]))
    except csv.Error as exc:
        raise ValueError(f"{path.name} line {reader.line_num}: invalid CSV") from exc
    header = [i for i, (_, row) in enumerate(rows) if row and row[0].upper() == "SAMPLE"
              and i + 1 < len(rows) and rows[i + 1][1] and rows[i + 1][1][0].upper() == "DESCRIPTION"]
    if len(header) != 1 or header[0] < 1:
        raise ValueError(f"{path.name}: expected one ALS method / SAMPLE / DESCRIPTION header")
    i = header[0]
    preamble = [row[0] for _, row in rows[:i-1] if row and row[0]]
    job = JOB.fullmatch(preamble[0]) if preamble else None
    if preamble and not job:
        raise ValueError(f"{path.name}: unsupported ALS certificate status or job header")
    if job and batch_id and batch_id != job[1]:
        raise ValueError(f"Job {job[1]} disagrees with supplied batch {batch_id}")
    batch = job[1] if job else batch_id
    if not batch or not re.fullmatch(r"[A-Za-z0-9._-]+", batch):
        raise ValueError("ALS file needs a confirmed job number. Supply --batch-id for a stripped preamble.")
    kind = "qc" if (job and job[2].lower() == "qc") or (not job and path.stem.upper().endswith("QC")) else "results"
    methods, names, units = (row for _, row in rows[i-1:i+2])
    if len(methods) != len(names) or len(units) != len(names) or methods[0]:
        raise ValueError(f"{path.name}: inconsistent ALS header widths or method row")
    ignored, columns = [], []
    for j in range(1, len(names)):
        alias = names[j]
        if alias.upper() in NON_ASSAY:
            ignored.append(f"{_column(j+1)} {alias}")
            continue
        element = parse_analyte(alias)
        if not element or not methods[j]:
            raise ValueError(f"{path.name} {_column(j+1)}: unsupported analyte or missing method for {alias!r}")
        columns.append((j, _column(j + 1), element, methods[j], parse_unit(units[j])))
    samples = [(line, row) for line, row in rows[i+2:] if any(row)]
    if not columns or not samples:
        raise ValueError(f"{path.name}: no analytical columns or sample rows")
    for line, row in samples:
        if not row[0] or len(row) != len(names):
            raise ValueError(f"{path.name} row {line}: missing sample label or wrong column count")
    # In QC reports the preamble counts client submissions, not the rows of controls.
    for entry in preamble:
        count = re.fullmatch(r"#\s*of\s+samples\s*:\s*(\d+)", entry, re.I)
        if kind == "results" and count and int(count[1]) != len(samples):
            raise ValueError(f"{path.name}: declared sample count does not match rows")
    return batch, kind, hashlib.sha256(data).hexdigest(), columns, samples, ignored


def _reviews(path: Optional[Path]) -> dict:
    if not path:
        return {}
    out = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if rows.fieldnames != FIELDS:
            raise ValueError(f"Expected ALS link columns {FIELDS}")
        for row in rows:
            if None in row or None in row.values():
                raise ValueError(f"Invalid review line {rows.line_num}")
            key = tuple(row[k] for k in KEY)
            if key in out:
                raise ValueError(f"Duplicate review line {rows.line_num}")
            values = tuple(row[k].strip() for k in FIELDS[len(KEY):])
            sample, relation, reference = values
            if any(values) and (not sample or not reference or relation not in {"primary", "reassay", "control"}
                                or sample.startswith(PREFIX)):
                raise ValueError(f"Line {rows.line_num}: provide sample_id, relation and reference together")
            out[key] = values
    return out


def source_id(batch: str, kind: str, line: int, label: str) -> str:
    return f"{PREFIX}{batch}:{kind}:{line}:{quote(label, safe='')}"


def read_als_csv(path: str | Path, batch_id: Optional[str] = None, links: Optional[Path] = None) -> ALSImport:
    """Read the original export. Only reviewed rows may refer to registered physical samples."""
    path = Path(path)
    batch, kind, digest, columns, samples, ignored = _layout(path, batch_id)
    review = _reviews(links)
    result = ALSImport(ignored_columns=ignored)
    seen = {}
    for line, row in samples:
        label = row[0]
        source = source_id(batch, kind, line, label)
        key = (batch, kind, digest, str(line), label)
        sample, relation, reference = review.pop(key, ("", "", ""))
        if kind == "qc" and relation and relation != "control":
            raise ValueError(f"QC row {line} can only link to a control")
        sample = sample or source
        result.links.append(dict(batch_id=batch, kind=kind, source_file=path.name, source_sha256=digest,
                                 source_row=line, source_label=label, sample_id=sample,
                                 relation=relation or "unlinked", reference=reference))
        for j, column, element, method, unit in columns:
            text = row[j]
            common = dict(assay_id=f"{source}:{column}", sample_id=sample, batch_id=batch,
                          method_code=method, element=element, raw_value=text, raw_unit=unit,
                          source_file=path.name, source_sha256=digest, source_row=line, source_column=column)
            try:
                parsed = parse_raw_value(text)
            except ValueError:
                result.errors.append(f"{column}{line}: review the reported text {text!r} with the lab")
                result.unmeasured.append(Unmeasured(**common, status=ResultStatus.UNREADABLE))
                continue
            if parsed is None:
                result.skipped_missing += 1
                result.unmeasured.append(Unmeasured(**common, status=ResultStatus.NOT_REPORTED))
                continue
            qualifier, number = parsed
            value = convert_to_ppm(number, unit)
            group = (sample, element, method)
            seen[group] = seen.get(group, 0) + 1
            result.repeats += seen[group] > 1
            result.records.append(AssayRaw(
                **common, qualifier=qualifier, numeric_value=value, unit="ppm", repeat_no=seen[group],
                lower_dl=value if qualifier == AssayQualifier.BELOW_DL else None,
                upper_dl=value if qualifier == AssayQualifier.ABOVE_DL else None,
            ))
    if review:
        raise ValueError("Review contains a stale hash or a mismatched job, label or row number")
    return result


def verify_links(links: pd.DataFrame, samples: pd.DataFrame) -> None:
    """A source row can only have one interpretation, with one primary per physical sample."""
    if links.empty:
        return
    if links.duplicated(["batch_id", "kind", "source_row"]).any():
        raise ValueError("Duplicate ALS submission row")
    registered = dict(zip(samples.sample_id, samples.sample_type))
    primary = links[links.relation == "primary"].sample_id
    if primary.duplicated().any():
        raise ValueError("Multiple primary rows for one sample. Confirm a reassay or use distinct IDs.")
    parents = set(primary)
    for r in links.itertuples():
        if r.kind not in {"results", "qc"}:
            raise ValueError("Unknown ALS job type")
        if r.relation == "unlinked":
            if r.sample_id != source_id(r.batch_id, r.kind, r.source_row, r.source_label) or r.sample_id in registered:
                raise ValueError("Unlinked ALS rows require their own provisional IDs")
            continue
        if not str(r.reference).strip() or r.sample_id not in registered:
            raise ValueError(f"Missing reference or unregistered sample {r.sample_id}")
        control = registered[r.sample_id] in QC_SAMPLE_TYPES
        if r.relation not in {"primary", "reassay", "control"} or (r.relation == "control") != control or (r.kind == "qc" and not control):
            raise ValueError(f"Invalid sample role for {r.sample_id}")
        if r.relation == "reassay" and r.sample_id not in parents:
            raise ValueError(f"Register the primary ALS row before its reassay for {r.sample_id}")


def compare_als(path: Path, part: pd.DataFrame, links: pd.DataFrame, scoped: bool) -> list[str]:
    """Walk the source matrix, independent of the importer’s emitted observations."""
    if links.empty or links.batch_id.nunique() != 1:
        return [f"{path.name}: missing or inconsistent ALS row links"]
    batch, kind, digest, columns, samples, _ = _layout(path, links.batch_id.iloc[0])
    by_line = {r.source_row: r for r in links.itertuples()}
    actual = {(r.source_row, r.source_column): r for r in part.itertuples()}
    if len(actual) != len(part):
        return [f"{path.name}: duplicate ALS cell"]
    problems = []
    for line, row in samples:
        link = by_line.pop(line, None)
        if scoped and link is None:
            continue
        if not link or (link.kind, link.source_label, link.source_sha256) != (kind, row[0], digest):
            problems.append(f"{path.name} row {line}: missing or mismatched ALS identity")
            continue
        for j, column, element, method, unit in columns:
            r = actual.pop((line, column), None)
            if r is None:
                problems.append(f"{path.name} {column}{line}: missing cell")
            elif r.result_id != f"{source_id(batch, kind, line, row[0])}:{column}":
                problems.append(f"{path.name} {column}{line}: changed ALS source ID")
            elif (r.sample_id, r.batch_id, r.raw_value, r.method_code, r.analyte, r.raw_unit) != (
                link.sample_id, batch, row[j], method, element, unit.value
            ):
                problems.append(f"{path.name} {column}{line}: changed identity, value, method, analyte or unit")
    if by_line or actual:
        problems.append(f"{path.name}: extra ALS rows or cells")
    return problems
