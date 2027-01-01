import ast
import json
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from open_geochem_ml.cli import app
from open_geochem_ml.core.conformance import validate
from open_geochem_ml.core.lab_csv import parse_lab_csv
from open_geochem_ml.core.record import ResultRecord, sha256
from open_geochem_ml.reproduce import validate_record

ROOT = Path(__file__).resolve().parent.parent
CASES = sorted((ROOT / "conformance" / "cases").iterdir())
PACKAGE = ROOT / "src" / "open_geochem_ml"
run = CliRunner().invoke


@pytest.mark.parametrize("case", CASES, ids=lambda p: p.name)
def test_certificate_gives_exactly_the_expected_results(case: Path) -> None:
    spec = json.loads((case / "case.json").read_text(encoding="utf-8"))
    res = parse_lab_csv(case / "certificate.csv", spec["batch_id"], spec["method_code"])
    got = [(r.source_row, r.source_column, r.sample_id, r.element, r.method_code, r.raw_value, r.raw_unit.value, "reported", r.qualifier.value, r.numeric_value) for r in res.records]
    got += [(r.source_row, r.source_column, r.sample_id, r.element, r.method_code, r.raw_value, r.raw_unit.value, r.status.value, None, None) for r in res.unmeasured]
    assert sorted(got, key=str) == sorted((tuple(e.values()) for e in spec["expected"]), key=str)
    assert sorted(res.ignored_columns + res.missing_unit_columns) == spec.get("columns_not_loaded", [])


@pytest.mark.parametrize(("layer", "may_use"), [("core", {"core"}), ("policies", {"core", "policies"}), ("apps", {"core", "apps"})])
def test_layers_only_depend_downwards(layer: str, may_use: set[str]) -> None:
    """Core must never learn about rules or models. This is what keeps the evidence neutral."""
    for file in (PACKAGE / layer).glob("*.py"):
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            names = [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else []
            for name in names:
                if name and name.startswith("open_geochem_ml"):
                    assert len(parts := name.split(".")) > 1 and parts[1] in may_use, f"{file.name} imports {name}"


def test_published_schema_matches_the_model() -> None:
    published = json.loads((ROOT / "spec" / "result.schema.json").read_text(encoding="utf-8"))
    assert published == ResultRecord.model_json_schema()


@pytest.fixture
def record(tmp_path: Path) -> tuple[Path, Path, Path]:
    """One batch with a code, an unreadable cell, an orphan, a failed blank, a follow-up and a correction."""
    lab, db, out = tmp_path / "lab", tmp_path / "x.duckdb", tmp_path / "record"
    lab.mkdir()
    (lab / "a.csv").write_text("SampleID,Cu_ppm\n\nS1,>10000\nS2,40\nS3,NSS\nS4,-1\nGHOST,7\nBLK,900\n")
    (lab / "b.csv").write_text("SampleID,Cu_%\nS1,3.2\n")
    (lab / "c.csv").write_text("SampleID,Cu_ppm\nS5,55\nS6,66\n")
    (lab / "c2.csv").write_text("SampleID,Cu_ppm\nS5,550\n")
    (tmp_path / "s.csv").write_text(
        "sample_id,project_id,sample_type,latitude,longitude\n" + "".join(f"S{i},P,soil,-12,27\n" for i in range(1, 7)) + "BLK,P,blank,,\n"
    )
    (tmp_path / "m.csv").write_text("method_code,lab_name,digestion_type,instrument,rank_priority,is_near_total\nM1,L,4_acid,ICP-MS,1,true\nOG,L,4_acid,ICP-OES,2,true\n")
    (tmp_path / "k.csv").write_text("element,max_ppm\nCu,10\n")
    base = ["ingest", "--db", str(db)]
    for args in (
        ["--samples", str(tmp_path / "s.csv"), "--methods", str(tmp_path / "m.csv"), "--blank-limits", str(tmp_path / "k.csv")],
        ["--assays", str(lab / "a.csv"), "--batch-id", "A", "--method", "M1"], ["--assays", str(lab / "b.csv"), "--batch-id", "B", "--method", "OG"],
        ["--assays", str(lab / "c.csv"), "--batch-id", "C", "--method", "M1"],
        ["--assays", str(lab / "c2.csv"), "--batch-id", "C-R1", "--method", "M1", "--supersedes", "C"],
    ):
        res = run(app, [*base, *args])
        assert res.exit_code == 0, res.output
    res = run(app, ["record", str(out), "--db", str(db)])
    assert res.exit_code == 0, res.output
    return out, lab, db


def test_record_passes_every_level_and_accounts_for_every_cell(record) -> None:
    out, lab, _ = record
    levels = validate_record(out, lab)
    assert len(levels) == 5
    assert [(r.level, r.passed, r.problems) for r in levels if not r.passed] == []
    results = pd.read_parquet(out / "results.parquet").set_index("result_id")
    state = pd.read_parquet(out / "states.parquet").set_index("result_id")["state"]
    got = {(results.at[i, "batch_id"], results.at[i, "sample_id"]): s for i, s in state.items()}
    assert got == {
        ("A", "S1"): "batch_rejected", ("A", "S2"): "batch_rejected", ("A", "S3"): "no_value", ("A", "S4"): "no_value",
        ("A", "GHOST"): "no_sample_metadata", ("A", "BLK"): "control", ("B", "S1"): "follow_up_withheld",
        ("C", "S5"): "superseded", ("C-R1", "S5"): "used", ("C", "S6"): "used",
    }
    decisions = pd.read_parquet(out / "decisions.parquet").set_index("sample_id")
    assert decisions.loc["S5", "value_ppm"] == 550
    assert set(decisions["policy"]) == {"default@1.0"}


def _tamper(out: Path, table: str, change) -> None:
    """Edit a table and repair the manifest, as a careless or dishonest writer would."""
    path = out / f"{table}.parquet"
    frame = pd.read_parquet(path)
    change(frame).to_parquet(path, index=False)
    manifest = json.loads((out / "manifest.json").read_text())
    manifest["files"][path.name]["sha256"] = sha256(path)
    (out / "manifest.json").write_text(json.dumps(manifest))


def _set(column: str, row: str, value):
    def change(f: pd.DataFrame) -> pd.DataFrame:
        f.loc[f["sample_id"] == row, column] = value
        return f
    return change


@pytest.mark.parametrize(("table", "change", "level"), [
    ("results", _set("raw_value", "S6", "67"), "L0 Preserve"),
    ("results", lambda f: f[f["sample_id"] != "S6"], "L3 Lineage"),
    ("results", _set("qualifier", "S1", "="), "L2 Meaning"),
    ("results", _set("value_ppm", "S6", 6600.0), "L2 Meaning"),
    ("results", _set("status", "S3", "reported"), "L2 Meaning"),
    ("results", lambda f: f.drop(columns="raw_value"), "L1 Structure"),
    ("states", lambda f: f.iloc[1:], "L3 Lineage"),
    ("decisions", _set("value_ppm", "S6", 9.0), "L4 Reproduce"),
])
def test_tampering_is_caught(record, table, change, level) -> None:
    out, lab, _ = record
    _tamper(out, table, change)
    levels = validate_record(out, lab)
    assert level in [r.level for r in levels if r.passed is False]
    assert run(app, ["validate", str(out), "--sources", str(lab)]).exit_code == 2


def test_a_file_changed_after_signing_is_caught(record) -> None:
    out, lab, _ = record
    pd.read_parquet(out / "states.parquet").iloc[1:].to_parquet(out / "states.parquet")
    assert "changed after the manifest" in run(app, ["validate", str(out)]).output
    (lab / "b.csv").write_text("SampleID,Cu_%\nS1,3.3\n")
    assert not validate(out, lab)[1].passed


def test_sources_are_optional_but_never_assumed(record) -> None:
    res = run(app, ["validate", str(record[0])])
    assert res.exit_code == 0 and "not tested" in res.output


def test_stored_batch_cannot_be_changed_by_reloading(record) -> None:
    _, lab, db = record
    (lab / "c.csv").write_text("SampleID,Cu_ppm\nS5,55\nS6,NSS\n")  # a number became a lab code
    args = ["ingest", "--db", str(db), "--assays", str(lab / "c.csv"), "--method", "M1", "--batch-id"]
    res = run(app, [*args, "C"])
    assert res.exit_code == 1 and "never" in res.output
    assert run(app, [*args, "C-R2", "--supersedes", "TYPO"]).exit_code == 1
    assert run(app, [*args, "C-R2", "--supersedes", "C"]).exit_code == 0
