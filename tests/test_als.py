"""Commercial multi-row lab exports and identity checks. No private certificates required."""

import csv
import hashlib
from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from open_geochem_ml.cli import app
from open_geochem_ml.core.als import read_als_csv
from open_geochem_ml.core.conformance import check_lineage, check_preserved
from open_geochem_ml.core.lab_csv import parse_lab_csv
from open_geochem_ml.core.record import read_record
from open_geochem_ml.core.samples import Sample
from open_geochem_ml.reproduce import save_record, validate_record
from open_geochem_ml.store import GeochemStore


def certificate(folder, job="SD001", rows=None, kind="Finalized"):
    rows = rows or [["14", "749", "<0.01", "", "90"], ["014", ">10000", "0.04", "-0.01", "91"]]
    path = folder / (job + ("QC" if kind == "QC" else "") + ".csv")
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([
            [job + " - " + kind], ["# of SAMPLES : " + str(len(rows))], [], [], [], [], [],
            ["", "ME-4ACD81", "S2", "ME-MS61", "PUL-QC"],
            ["SAMPLE", "Cu", "ASCu", "Co", "Pass75um"],
            ["DESCRIPTION", "ppm", "%", "ppb", "%"], *rows,
        ])
    return path


def review(file: Path, entries: dict):
    out = file.with_suffix(".review.csv")
    read_als_csv(file).write_template(out)
    with out.open(newline="") as f:
        rows = list(csv.reader(f))
    for i, values in entries.items():
        rows[i][-3:] = list(values)
    with out.open("w", newline="") as f:
        csv.writer(f).writerows(rows)
    return out


def sample(sid):
    return Sample(sample_id=sid, project_id="P", sample_type="soil", latitude=-12, longitude=27)


def test_headers_methods_units_qualifiers_and_stable_source_ids(tmp_path):
    file = certificate(tmp_path)
    data = read_als_csv(file)
    assert len(data.records) == 4 and len(data.unmeasured) == 2
    assert [u.status.value for u in data.unmeasured] == ["not_reported", "unreadable"]
    assert data.unmeasured[-1].raw_value == "-0.01"
    assert data.ignored_columns == ["ALS:E Pass75um"]
    a, b, c, d = data.records
    assert (a.source_sha256, a.source_column, a.source_row) == (hashlib.sha256(file.read_bytes()).hexdigest(), "ALS:B", 11)
    assert (a.method_code, b.method_code, a.element, b.element) == ("ME-4ACD81", "S2", "Cu", "CuAS")
    assert (b.raw_unit.value, b.qualifier.value, b.lower_dl, b.numeric_value) == ("wt%", "<", 100, 100)
    assert c.qualifier.value == ">" and c.upper_dl == 10000
    assert a.sample_id != c.sample_id and c.sample_id.endswith(":014") and d.numeric_value == 400
    assert a.assay_id == read_als_csv(file).records[0].assay_id


def test_multi_job_identity_and_evidence_only_record(tmp_path):
    jobs = [certificate(tmp_path, f"SD{i:03}", [["14", cu, "0.2", "3", "90"]])
            for i, cu in enumerate(["749", "1", "1"])]
    with GeochemStore(":memory:") as store:
        store.upsert_samples([sample("14")])
        for file in jobs:
            data = read_als_csv(file)
            assert store.add_als(data).new == 3
            assert store.add_als(data).unchanged == 3
        assert len(store._table("als_rows")) == 3
        with pytest.raises(ValueError, match="Nothing to export"):
            store.export_ml_geoparquet(tmp_path / "unsafe.parquet")
        save_record(store, tmp_path / "evidence")
    assert not (tmp_path / "unsafe.parquet").exists()
    assert all(level.passed for level in validate_record(tmp_path / "evidence", tmp_path))
    _, tables = read_record(tmp_path / "evidence")
    cu = tables["results"].query("analyte == 'Cu'")
    assert cu.sample_id.nunique() == 3 and sorted(cu.value_ppm) == [1, 1, 749]
    assert tables["decisions"].empty and set(tables["states"].state) == {"no_sample_metadata"}
    tables["results"] = tables["results"].drop(cu.index[0])
    assert check_preserved(tables, tmp_path).passed is False


def test_control_rows_and_duplicate_labels_stay_separate(tmp_path):
    file = certificate(tmp_path, kind="QC", rows=[["BLANK", "<1", "", "", ""]] * 2)
    data = read_als_csv(file)
    assert data.records[0].sample_id != data.records[1].sample_id
    assert len(data.unmeasured) == 4 and all(r["kind"] == "qc" for r in data.links)
    with pytest.raises(ValueError, match="control"):
        read_als_csv(file, links=review(file, {1: ("FIELD-1", "primary", "register")}))
    with GeochemStore(":memory:") as store:
        store.add_als(read_als_csv(certificate(tmp_path)))
        store.add_als(data)
        save_record(store, tmp_path / "r")
    assert all(r.passed for r in validate_record(tmp_path / "r", tmp_path))


def test_reviewed_map_and_reassay_require_explicit_evidence(tmp_path):
    a, b = certificate(tmp_path, "TEST01"), certificate(tmp_path, "TEST02", [["14", "751", "0.01", "", ""]])
    first = read_als_csv(a, links=review(a, {1: ("FIELD-1", "primary", "register row 1")}))
    repeat = read_als_csv(b, links=review(b, {1: ("FIELD-1", "reassay", "dispatch 2")}))
    with GeochemStore(":memory:") as store:
        with pytest.raises(ValueError, match="unregistered"):
            store.add_als(first)
        assert store._table("assays_raw").empty and store._table("als_rows").empty
        store.upsert_samples([sample("FIELD-1")])
        with pytest.raises(ValueError, match="primary"):
            store.add_als(repeat)
        store.add_als(first)
        repeat.links[0]["relation"] = "primary"
        with pytest.raises(ValueError, match="Multiple primary"):
            store.add_als(repeat)
        repeat.links[0]["relation"] = "reassay"
        store.add_als(repeat)
        d = store.decide()
        assert d.decisions[d.decisions.element == "Cu"].value_ppm.item() == 750
        save_record(store, tmp_path / "r", project_id="P")
        save_record(store, tmp_path / "all")
    assert all(r.passed for r in validate_record(tmp_path / "r", tmp_path))
    assert all(r.passed for r in validate_record(tmp_path / "all", tmp_path))
    _, tables = read_record(tmp_path / "r")
    assert set(tables["als_rows"].reference) == {"register row 1", "dispatch 2"}
    tables["als_rows"].loc[0, "sample_id"] = "WRONG"
    assert check_lineage(tables).passed is False


@pytest.mark.parametrize("change", ["hash", "label", "reference", "job", "row", "duplicated"])
def test_review_must_match_exact_certificate(tmp_path, change):
    file = certificate(tmp_path)
    mapping = review(file, {1: ("FIELD-1", "primary", "dispatch")})
    with mapping.open(newline="") as f:
        rows = list(csv.reader(f))
    if change == "duplicated":
        rows.append(rows[1])
    else:
        index = {"hash": 2, "label": 4, "reference": 7, "job": 0, "row": 3}[change]
        rows[1][index] = ""
    with mapping.open("w", newline="") as f:
        csv.writer(f).writerows(rows)
    with pytest.raises(ValueError):
        read_als_csv(file, links=mapping)


@pytest.mark.parametrize(("before", "after"), [
    ("SAMPLES : 2", "SAMPLES : 5"), ("SAMPLE,Cu", "SAMPLE,Mystery"),
    ("ME-4ACD81", ""), ("14,749", ",749"), ("14,749", "14,749,3"), ("Finalized", "Pending"),
])
def test_bad_layout_refused_without_silent_skips(tmp_path, before, after):
    path = certificate(tmp_path)
    path.write_text(path.read_text().replace(before, after))
    with pytest.raises(ValueError):
        read_als_csv(path)


def test_unreviewed_flat_csv_cannot_average_labels_across_jobs(tmp_path):
    with GeochemStore(":memory:") as store:
        store.upsert_samples([sample("14"), sample("OTHER")])
        for i, text in enumerate(["749", "1", "1"]):
            path = tmp_path / f"job{i}.csv"
            path.write_text(f"SampleID,Cu_ppm\n14,{text}\n" + ("OTHER,5\n" if i == 0 else ""))
            data = parse_lab_csv(path, f"JOB{i}", "ME-4ACD81")
            store.add_assays(data.records)
        d = store.decide()
        assert d.decisions.sample_id.tolist() == ["OTHER"]
        assert (d.states == "identity_review").sum() == 3
        assert any("Verify identity" in w for w in d.warnings)
        save_record(store, tmp_path / "r")
    assert all(x.passed for x in validate_record(tmp_path / "r", tmp_path))


def test_cli_template_and_stale_reimport(tmp_path):
    db, file = tmp_path / "d.duckdb", certificate(tmp_path)
    template = tmp_path / "links.csv"
    args = ["ingest", "--assays", str(file), "--db", str(db), "--als"]
    run = CliRunner().invoke
    assert run(app, [*args, "--write-links", str(template)]).exit_code == 0
    assert not db.exists()
    assert run(app, [*args, "--write-links", str(template)]).exit_code != 0
    assert run(app, [*args, "--batch-id", "WRONG"]).exit_code != 0
    assert run(app, [*args, "--als-links", str(template)]).exit_code == 0
    file.write_text(file.read_text().replace("014,", "015,"))
    assert run(app, args).exit_code != 0
    with GeochemStore(db) as store:
        assert set(store._table("als_rows").source_label) == {"014", "14"}


def test_later_review_does_not_rewrite_lab_cells(tmp_path):
    file = certificate(tmp_path)
    data = read_als_csv(file)
    with GeochemStore(":memory:") as store:
        store.add_als(data)
        old = store.con.execute("SELECT * FROM assays_raw ORDER BY ALL").fetchall()
        store.upsert_samples([sample("FIELD-14"), sample("OTHER")])
        mapped = read_als_csv(file, links=review(file, {1: ("FIELD-14", "primary", "dispatch A")}))
        assert store.add_als(mapped).new == 0
        assert store.add_als(data).new == 0
        assert store.trace("FIELD-14", "Cu").raw_value.item() == "749"
        assert store.decide().decisions.sample_id.unique().tolist() == ["FIELD-14"]
        features = tmp_path / "features.parquet"
        store.export_ml_geoparquet(features)
        exported = pd.read_parquet(features)
        assert exported.sample_id.tolist() == ["FIELD-14"]
        assert exported.Cu_ppm.item() == 749
        mapped.links[0]["sample_id"] = "OTHER"
        with pytest.raises(ValueError, match="confirmed sample link"):
            store.add_als(mapped)
        assert old == store.con.execute("SELECT * FROM assays_raw ORDER BY ALL").fetchall()
        save_record(store, tmp_path / "record")
    assert all(r.passed for r in validate_record(tmp_path / "record", tmp_path))


def test_qc_link_uses_registered_control_and_stays_out_of_features(tmp_path):
    file = certificate(tmp_path, kind="QC", rows=[["BLANK", "<1", "", "", ""]])
    data = read_als_csv(file, links=review(file, {1: ("BLK", "control", "QC page 1")}))
    with GeochemStore(":memory:") as store:
        store.upsert_samples([sample("BLK")])
        with pytest.raises(ValueError, match="sample role"):
            store.add_als(data)
        store.upsert_samples([Sample(sample_id="BLK", project_id="P", sample_type="blank")])
        store.add_als(data)
        assert store.run_qaqc().sample_id.tolist() == ["BLK"]
        assert store.decide(allow_empty=True).decisions.empty
        save_record(store, tmp_path / "r")
    assert all(r.passed for r in validate_record(tmp_path / "r", tmp_path))
    _, tables = read_record(tmp_path / "r")
    assert set(tables["results"].sample_role) == {"blank"}
    assert tables["als_rows"].relation.tolist() == ["control"]


def test_missing_inventory_and_tampered_cells_are_detected(tmp_path):
    file = certificate(tmp_path)
    with GeochemStore(":memory:") as store:
        data = read_als_csv(file)
        with pytest.raises(ValueError, match="add_als"):
            store.add_assays(data.records)
        store.add_als(data)
        save_record(store, tmp_path / "r")
    _, tables = read_record(tmp_path / "r")
    tables["results"].loc[0, "raw_value"] = "9999"
    assert check_preserved(tables, tmp_path).passed is False
    del tables["als_rows"]
    assert check_lineage(tables).passed is False
    assert check_preserved(tables, tmp_path).passed is False
