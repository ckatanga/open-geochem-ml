"""
Check an assay evidence record against the specification.

L0 Preserve    every cell matches the file the laboratory delivered
L1 Structure   required tables and fields are present and valid
L2 Meaning     numbers, units and qualifiers follow from the reported text
L3 Lineage     nothing points at a result, sample or batch that is not there, and nothing is missing
L4 Reproduce   the named policy gives the same decisions again (see open_geochem_ml.reproduce)
"""

import csv
import io
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import pandas as pd
from pydantic import ValidationError

from open_geochem_ml.core.als import FIELDS, PREFIX, compare_als, verify_links
from open_geochem_ml.core.coverage import SCOPE_FILE, compare_workbook, read_scope
from open_geochem_ml.core.lab_csv import parse_raw_value
from open_geochem_ml.core.record import (
    MANIFEST,
    REQUIRED_TABLES,
    SPEC_VERSION,
    ResultRecord,
    read_record,
    sha256,
)
from open_geochem_ml.core.results import ConcentrationUnit, ResultStatus
from open_geochem_ml.core.units import convert_to_ppm, parse_header

RESULT_SEPARATOR = "; "
RECOMMENDED = ["lab_name", "digestion", "instrument", "near_total", "source_file"]


@dataclass
class LevelReport:
    level: str
    passed: Optional[bool]  # None means the level could not be tested
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _rows(table: pd.DataFrame) -> list[dict]:
    return [{k: None if pd.isna(v) else v for k, v in row.items()} for row in table.to_dict("records")]


def _read_lines(path: Path) -> tuple[list[str], dict[int, dict]]:
    reader = csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8-sig"), newline=""))
    cells = {}
    for row in reader:
        cells[reader.line_num] = row
    return list(reader.fieldnames or []), cells


def _report(level: str, problems: list[str], notes: Optional[list[str]] = None) -> LevelReport:
    return LevelReport(level, not problems, problems, notes or [])


def check_structure(folder: Path, manifest: dict, tables: dict[str, pd.DataFrame]) -> LevelReport:
    problems, notes = [], []
    if manifest.get("spec") != "assay-evidence" or manifest.get("spec_version") != SPEC_VERSION:
        problems.append(f"{MANIFEST}: expected assay-evidence {SPEC_VERSION}, found {manifest.get('spec')} {manifest.get('spec_version')}")
    for key in ("licence", "confidentiality", "policy"):
        if not manifest.get(key):
            problems.append(f"{MANIFEST}: '{key}' is missing")
    for name, about in manifest.get("files", {}).items():
        path = folder / Path(name).name
        if not path.exists():
            problems.append(f"{name} is listed but missing")
        elif sha256(path) != about.get("sha256"):
            problems.append(f"{name} was changed after the manifest was written")
    problems += [f"table '{t}' is missing" for t in REQUIRED_TABLES if t not in tables]
    if "results" in tables:
        for i, row in enumerate(_rows(tables["results"])):
            try:
                ResultRecord(**row)
            except ValidationError as exc:
                e = exc.errors()[0]
                problems.append(f"results row {i}: {'.'.join(map(str, e['loc']))}: {e['msg']}")
        ids = tables["results"].get("result_id", pd.Series(dtype=object))
        problems += [f"result_id used twice: {x}" for x in ids[ids.duplicated()].unique()]
        empty = [c for c in RECOMMENDED if c not in tables["results"] or tables["results"][c].isna().any()]
        if empty:
            notes.append(f"Recommended fields with gaps: {empty}")
    if "als_rows" in tables:
        absent = set([*FIELDS, "source_file"]) - set(tables["als_rows"])
        if absent:
            problems.append(f"Missing ALS fields {sorted(absent)}")
        elif tables["als_rows"].isna().any().any():
            problems.append("Incomplete ALS rows")
    return _report("L1 Structure", problems, notes)


def check_meaning(tables: dict[str, pd.DataFrame]) -> LevelReport:
    problems = []
    for row in _rows(tables["results"]):
        name = row["result_id"]
        try:
            parsed = None if row.get("code_meaning") else parse_raw_value(row["raw_value"])
            status = ResultStatus.NOT_REPORTED if parsed is None else ResultStatus.REPORTED
        except ValueError:
            parsed, status = None, ResultStatus.UNREADABLE
        if row["status"] != status.value:
            problems.append(f"{name}: '{row['raw_value']}' is {status.value}, recorded as {row['status']}")
        elif row.get("code_meaning") and any(ch.isdigit() for ch in row["raw_value"]):
            problems.append(f"{name}: '{row['raw_value']}' contains a number, so it cannot be declared a code")
        elif parsed is None:
            if row["value_ppm"] is not None or row["qualifier"] is not None:
                problems.append(f"{name}: '{row['raw_value']}' holds no result but has a value or qualifier")
        else:
            qualifier, number = parsed
            expected = convert_to_ppm(number, ConcentrationUnit(row["raw_unit"]))
            if row["qualifier"] != qualifier.value:
                problems.append(f"{name}: '{row['raw_value']}' has qualifier {qualifier.value}, recorded as {row['qualifier']}")
            if row["value_ppm"] is None or not math.isclose(row["value_ppm"], expected, rel_tol=1e-9, abs_tol=1e-9):
                problems.append(f"{name}: '{row['raw_value']}' {row['raw_unit']} is {expected} ppm, recorded as {row['value_ppm']}")
    return _report("L2 Meaning", problems)


def check_lineage(tables: dict[str, pd.DataFrame]) -> LevelReport:
    problems = []
    results, states, decisions, samples = (tables[t] for t in ("results", "states", "decisions", "samples"))
    ids, batches, known = set(results["result_id"]), set(results["batch_id"]), set(samples["sample_id"])
    seen = states["result_id"]
    problems += [f"state for a result that is not in the record: {x}" for x in sorted(set(seen) - ids)]
    problems += [f"result with no state: {x}" for x in sorted(ids - set(seen))]
    problems += [f"result with two states: {x}" for x in sorted(set(seen[seen.duplicated()]))]
    state = dict(zip(seen, states["state"]))
    chosen = set()
    for row in decisions.itertuples():
        for x in row.result_ids.split(RESULT_SEPARATOR):
            if x not in ids:
                problems.append(f"decision for {row.sample_id} {row.element} uses a result that is not in the record: {x}")
            elif row.included_in_features and state.get(x) != "used":
                problems.append(f"{x} was chosen but its state is '{state.get(x)}'")
            elif row.included_in_features:
                chosen.add(x)
    problems += [f"{x} is marked used but no decision uses it" for x in sorted({k for k, v in state.items() if v == "used"} - chosen)]
    problems += [f"QC check on a result that is not in the record: {x}" for x in sorted(set(tables["qc"]["result_id"].dropna()) - ids)]
    for row in tables["batch_links"].itertuples():
        problems += [f"batch link names a batch that is not in the record: {b}" for b in (row.batch_id, row.supersedes) if b not in batches]
    for row in results[["sample_id", "sample_role"]].drop_duplicates().itertuples():
        if (row.sample_id in known) == (row.sample_role == "unknown"):
            problems.append(f"sample {row.sample_id} has role '{row.sample_role}' but {'is' if row.sample_id in known else 'is not'} described")
    als = results[results.get("source_column", pd.Series("", index=results.index)).astype(str).str.startswith(PREFIX)]
    if len(als) or "als_rows" in tables:
        links = tables.get("als_rows", pd.DataFrame())
        columns = ["source_file", "source_sha256", "source_row", "batch_id", "sample_id"]
        if links.empty or set(links[columns].itertuples(index=False, name=None)) != set(als[columns].itertuples(index=False, name=None)):
            problems.append("ALS row inventory and result identities differ")
        else:
            try:
                verify_links(links, samples)
            except ValueError as exc:
                problems.append(str(exc))
    parents = samples["parent_sample_id"].dropna()
    problems += [f"duplicate points at a sample that is not described: {x}" for x in sorted(set(parents) - known)]
    return _report("L3 Lineage", problems)


def check_preserved(tables: dict[str, pd.DataFrame], sources: Optional[Path], project: Optional[str] = None) -> LevelReport:
    """Compare the record with the lab's own files, in both directions."""
    results = tables["results"]
    if sources is None:
        return LevelReport("L0 Preserve", None, notes=["Not tested. Give the folder that holds the original lab files."])
    try:
        scopes = read_scope(sources, project)
    except (OSError, ValueError) as exc:
        return _report("L0 Preserve", [f"{SCOPE_FILE}: {exc}"])
    problems, notes, incomplete = [], [], False
    fields = ["source_file", "source_sha256", "source_column", "source_row"]
    refs = results.reindex(columns=fields).replace("", None)
    missing = refs.isna().any(axis=1)
    if missing.any():
        problems.append(f"{missing.sum()} result(s) lack a file, hash, column or row")
    parts = dict(iter(results[~missing].groupby("source_file")))
    inventories = dict(iter(tables["als_rows"].groupby("source_file"))) if "als_rows" in tables else {}
    if not parts and not scopes:
        problems.append("No source cells to compare")
    # Iterate the independent inventory too, even if ingestion lost a whole workbook.
    for name in sorted(parts.keys() | scopes.keys() | inventories.keys()):
        part = parts.get(name, results.iloc[:0])
        scope = scopes.get(name)
        path = sources / Path(name).name
        if not path.is_file():
            problems.append(f"{name} was not found")
            continue
        digest = sha256(path)
        if (scope and scope.sha256 != digest) or (len(part) and not part["source_sha256"].eq(digest).all()):
            problems.append(f"{name} is not the file that was loaded: its hash differs")
            continue
        if name in inventories or part.source_column.astype(str).str.startswith(PREFIX).any():
            try:
                issues = compare_als(path, part, inventories.get(name, pd.DataFrame()), project is not None)
            except (OSError, ValueError) as exc:
                problems.append(f"{name}: {exc}")
                continue
            problems += issues
            if not issues:
                notes.append(f"{name}: checked {len(part)} analytical cells and their submission links.")
            continue
        if path.suffix.lower() == ".xlsx":
            try:
                issues = compare_workbook(path, part, scope)
            except (ValueError, OSError) as exc:
                problems.append(f"{name}: {exc}")
                continue
            problems += issues
            if scope is None:
                incomplete = True
                notes.append(f"{name}: compared recorded values only. Supply {SCOPE_FILE} to verify completeness.")
            elif not issues:
                notes.append(f"{name}: verified all {len(part)} expected cells exactly once.")
            continue
        headers, cells = _read_lines(path)
        held = set()
        for row in part.itertuples():
            if (row.source_row, row.source_column) in held:
                problems.append(f"{name} line {row.source_row}, {row.source_column}: duplicate cell")
            held.add((row.source_row, row.source_column))
            text = cells.get(row.source_row, {}).get(row.source_column)
            if text is None or text.strip() != row.raw_value:
                problems.append(f"{name} line {row.source_row}, {row.source_column}: file has '{text}', record has '{row.raw_value}'")
        # The other direction: nothing in the file was left behind for a sample that is in the record.
        columns = [c for c in headers if (h := parse_header(c)) and h[1]]
        here = set(part["sample_id"])
        missed = [
            (line, c) for line, row in cells.items() if here & {(v or "").strip() for v in row.values() if isinstance(v, str)}
            for c in columns if (line, c) not in held
        ]
        if missed:
            problems.append(f"{name}: {len(missed)} assay cell(s) are not in the record, first at line {missed[0][0]}, {missed[0][1]}")
        other = [c for c in headers if c not in columns and c not in set(part["source_column"])]
        if len(other) > 1:  # one of them is the sample ID
            notes.append(f"{name}: columns not read as assays: {other}")
    if incomplete and not problems:
        return LevelReport("L0 Preserve", None, notes=notes)
    return _report("L0 Preserve", problems, notes)


def validate(folder: Path, sources: Optional[Path] = None) -> list[LevelReport]:
    """Run L0 to L3. Later levels are not tested when the structure is broken."""
    manifest, tables = read_record(folder)
    structure = check_structure(folder, manifest, tables)
    if not structure.passed:
        skipped = [LevelReport(x, None, notes=["Not tested, because L1 failed."]) for x in ("L0 Preserve", "L2 Meaning", "L3 Lineage")]
        return [skipped[0], structure, *skipped[1:]]
    return [check_preserved(tables, sources, manifest.get("project")), structure, check_meaning(tables), check_lineage(tables)]
