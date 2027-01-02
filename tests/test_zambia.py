"""The unmodified Zambian workbooks, offline, and the rules they taught."""

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook
from test_storage import assay, sample
from typer.testing import CliRunner

from open_geochem_ml.cli import app
from open_geochem_ml.core.conformance import check_preserved
from open_geochem_ml.core.methods import AnalyticalMethod
from open_geochem_ml.core.record import sha256
from open_geochem_ml.core.workbook import Layout, read_workbook
from open_geochem_ml.policies.resolve import to_ppm
from open_geochem_ml.policies.screens import screen
from open_geochem_ml.reproduce import save_record, validate_record
from open_geochem_ml.store import GeochemStore

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def built(tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("zambia")
    subprocess.run([sys.executable, str(ROOT / "examples" / "run_zambia.py"), "--out", str(out)], check=True, capture_output=True)
    return out


def test_published_summary_is_current(built) -> None:
    assert json.loads((built / "summary.json").read_text()) == json.loads((ROOT / "examples" / "zambia" / "summary.json").read_text())


def test_codes_signs_and_leach_steps_keep_their_meaning(built) -> None:
    r = pd.read_parquet(built / "record" / "results.parquet")
    nd = r[r["raw_value"] == "nd"]
    assert len(nd) == 80 and set(nd["status"]) == {"not_reported"} and set(nd["code_meaning"]) == {"not determined"}
    negative = r[r["raw_value"].str.startswith("-")]
    assert len(negative) == 22 and set(negative["status"]) == {"unreadable"} and negative["value_ppm"].isna().all()
    assert {"Cu", "Cu_F1", "Cu_F4"} <= set(r["analyte"])
    mno = r[(r["analyte"] == "MnO") & (r["sample_id"] == "KAFUE-M25-5")].iloc[0]
    assert (mno["raw_value"], mno["qualifier"], mno["value_ppm"], mno["lower_limit_ppm"]) == ("<0.01", "<", 100, 100)


def test_leach_steps_never_fill_in_for_total_copper(built) -> None:
    k = pd.read_parquet(built / "kafue.parquet").set_index("sample_id")
    assert pd.notna(k.loc["KAFUE-LU5-125", "Cu_F1_ppm"])
    d = pd.read_csv(built / "kafue.decisions.csv")
    assert not d[d["element"] == "Cu"]["method_code"].str.startswith("SEQ").any()


def test_screens_flag_the_blank_copper_and_the_half_limits(built) -> None:
    f = pd.read_parquet(built / "record" / "flags.parquet")
    lost = f[f["flag"] == "possible_lost_over_range"]
    assert lost[["sample_id", "element"]].values.tolist() == [["KAFUE-MUF3-40", "Cu"]]
    half = f[f["detail"].str.contains("exactly half")]
    assert sorted(half["sample_id"]) == ["SLAG-Z12", "SLAG-Z13A"]
    assert (f["flag"] == "possible_mill_contamination").sum() == 50


def test_scanner_cannot_overrule_a_laboratory(tmp_path) -> None:
    with GeochemStore(tmp_path / "t.duckdb") as s:
        s.upsert_methods([
            AnalyticalMethod(method_code="MS61", lab_name="L", digestion_type="4_acid", instrument="ICP-MS", rank_priority=10, is_near_total=True),
            AnalyticalMethod(method_code="GUN", lab_name="L", digestion_type="none", instrument="pXRF", rank_priority=1),
        ])
        s.upsert_samples([sample("LOW"), sample("HIGH"), sample("ONLY")])
        s.add_assays([
            assay("LOW", "<0.5", element="As"), assay("LOW", "4.7", "GUN", element="As", batch="G"),
            assay("HIGH", ">10000"), assay("HIGH", "18817", "GUN", batch="G"), assay("ONLY", "300", "GUN", batch="G"),
        ])
        d = s.decide()
        got = d.judged.set_index("sample_id")
        assert got.loc["LOW", ["qualifier", "value_ppm"]].tolist() == ["<", 0.5]
        assert got.loc["HIGH", ["qualifier", "value_ppm"]].tolist() == [">", 10000]
        assert got.loc["ONLY", "value_ppm"] == 300 and got["included_in_features"].all()
        assert any("only from a portable XRF" in w for w in d.warnings)


def _book(path: Path, rows: list[list]) -> None:
    book = Workbook()
    book.active.title = "Lab"
    for row in rows:
        book.active.append(row)
    book.save(path)


LAYOUT = {"id": "x", "version": "1", "sheet": "Lab", "sample_id": [{"column": "A"}],
          "blocks": [{"batch_id": "B", "rows": [3, 5], "header_row": 1, "unit_row": 2, "methods": {"B:C": "M"}}]}


def test_same_code_means_only_what_the_file_declares(tmp_path) -> None:
    _book(tmp_path / "l.xlsx", [["ID", "Cu", "Zn"], [None, "%", "ppm"], ["S1", 1.5, "nd"], ["S2", None, 7], [None, None, None]])
    plain = read_workbook(tmp_path / "l.xlsx", Layout(**LAYOUT))
    assert [u.status.value for u in plain.unmeasured] == ["unreadable", "not_reported"]
    declared = read_workbook(tmp_path / "l.xlsx", Layout(**LAYOUT, codes={"nd": "not determined"}))
    assert [(u.status.value, u.code_meaning) for u in declared.unmeasured] == [("not_reported", "not determined"), ("not_reported", None)]
    assert [(r.numeric_value, r.source_row, r.source_column) for r in declared.records] == [(15000, 3, "Lab!B"), (7, 4, "Lab!C")]


def test_undeclared_columns_and_orphan_rows_are_reported(tmp_path) -> None:
    _book(tmp_path / "l.xlsx", [["ID", "Cu", "Mystery"], [None, "%", "ppm"], [None, 1.5, 2]])
    res = read_workbook(tmp_path / "l.xlsx", Layout(**LAYOUT))
    assert res.ignored_columns == ["Lab!C Mystery"] and "without a sample ID" in res.errors[0]


def test_changed_workbook_cell_is_caught(tmp_path) -> None:
    lab = tmp_path / "lab"
    lab.mkdir()
    _book(lab / "l.xlsx", [["ID", "Cu", "Zn"], [None, "%", "ppm"], ["S1", 1.5, "nd"]])
    res = read_workbook(lab / "l.xlsx", Layout(**LAYOUT, codes={"nd": "not determined"}))
    with GeochemStore(tmp_path / "t.duckdb") as s:
        s.upsert_samples([sample("S1")])
        s.add_assays(res.records, res.unmeasured)
        save_record(s, tmp_path / "r")
    check = CliRunner().invoke(app, ["validate", str(tmp_path / "r"), "--sources", str(lab)])
    assert check.exit_code == 2 and "not tested" in check.output and "workbook-scope.json" in check.output
    scope = {
        "file": "l.xlsx", "sha256": sha256(lab / "l.xlsx"),
        "sheets": [{"name": "Lab", "ranges": ["B3:C3"], "count": 2}],
    }
    (lab / "workbook-scope.json").write_text(json.dumps({"version": 1, "workbooks": [scope]}))
    assert all(x.passed for x in validate_record(tmp_path / "r", lab))
    path = tmp_path / "r" / "results.parquet"
    f = pd.read_parquet(path)
    f.loc[f["analyte"] == "Cu", ["raw_value", "value_ppm"]] = ["1.6", 16000.0]
    f.to_parquet(path, index=False)

    assert "file has '1.5', record has '1.6'" in check_preserved({"results": f}, lab).problems[0]


def test_lost_over_range_needs_enough_shared_samples() -> None:
    rows = [assay(f"S{i}", str(100 * i), batch="L") for i in range(1, 12)] + [assay(f"S{i}", str(120 * i), "MS41", batch="X") for i in range(1, 13)]
    a = to_ppm(pd.DataFrame([r.model_dump(mode="json") for r in rows]))
    blank = pd.DataFrame([{"assay_id": "b", "sample_id": "S12", "batch_id": "L", "element": "Cu", "method_code": "MS61", "raw_value": "", "status": "not_reported"}])
    assert screen(a, blank)["flag"].tolist() == ["possible_lost_over_range"]
    assert screen(a[~a["sample_id"].isin([f"S{i}" for i in range(1, 6)])], blank).empty
    assert screen(a, blank.assign(raw_value="NSS")).empty


def test_workbook_coverage_is_independent_of_retained_rows(built) -> None:
    results = pd.read_parquet(built / "record" / "results.parquet")
    sources = ROOT / "examples" / "zambia" / "source"
    target = results.source_column.eq("Mag. Susc. and EDXRF data!Q") & results.source_row.eq(127)
    blank = results.source_column.eq("ICP-MS data!BC") & results.source_row.eq(30)
    assert results.loc[target, "raw_value"].item() == "18817.12"
    assert results.loc[blank, "status"].item() == "not_reported"
    # Replacing a dropped measurement with another cell defeats a row-count-only check.
    swapped = pd.concat([results[~target], results[blank]], ignore_index=True)
    assert len(swapped) == len(results) == 12264
    report = check_preserved({"results": swapped}, sources)
    assert report.passed is False
    assert any("duplicate cell" in msg and "BC30" in msg for msg in report.problems)
    assert any("missing cell" in msg and "Q127" in msg for msg in report.problems)
    for mask, expected in (
        (target, "Q127"),
        (blank, "BC30"),
        (results.source_column.str.startswith("Sequential extraction data!"), "864 missing"),
        (results.sample_id.str.startswith("SLAG-"), "864 missing"),
    ):
        report = check_preserved({"results": results[~mask]}, sources)
        assert report.passed is False and expected in report.problems[0]
    kafue = results[results.sample_id.str.startswith("KAFUE-")]
    assert check_preserved({"results": kafue}, sources, "KAFUE").passed is True


def test_scope_rejects_bad_ranges_hashes_and_addresses(tmp_path) -> None:
    path = tmp_path / "l.xlsx"
    _book(path, [["ID", "Cu", "Zn"], [None, "%", "ppm"], ["S1", 1.5, 7]])
    sheet = {"name": "Lab", "ranges": ["B3:B3"], "count": 1}
    book = {"file": path.name, "sha256": sha256(path), "sheets": [sheet]}
    record = {"source_file": path.name, "source_sha256": book["sha256"], "source_column": "Lab!B",
              "source_row": 3, "raw_value": "1.5"}

    def verify(**changes):
        (tmp_path / "workbook-scope.json").write_text(json.dumps({"version": 1, "workbooks": [book]}))
        return check_preserved({"results": pd.DataFrame([{**record, **changes}])}, tmp_path)

    assert verify().passed is True
    assert verify(source_sha256=None).passed is False
    assert verify(source_column=None).passed is False
    assert "unexpected" in verify(source_column="Lab!C", raw_value="7").problems[0]
    assert verify(source_sha256="0" * 64).passed is False
    sheet["ranges"].append("B3:C3")
    assert "Overlapping" in verify().problems[0]
    sheet["ranges"] = ["B3:C3"]
    assert "ranges cover" in verify().problems[0]
    book["sha256"] = "0" * 64
    assert "hash differs" in verify().problems[0]


def test_copper_methods_and_sample_media_are_traceable(built) -> None:
    k = pd.read_parquet(built / "kafue.parquet").set_index("sample_id")
    assert set(k["sample_type"]) == {"stream_sediment"}
    assert k.Cu_ppm_method.value_counts().to_dict() == {"XRF-RAW": 343, "BV-GROUP-2": 49}
    d = pd.read_csv(built / "kafue.decisions.csv")
    cu = d[d.element.eq("Cu") & d.included_in_features].set_index("sample_id").loc[k.index]
    for suffix, key in (("method", "method_code"), ("batch", "batch_id"), ("result_ids", "result_ids")):
        assert k[f"Cu_ppm_{suffix}"].tolist() == cu[key].tolist()
    split = pd.read_csv(built / "kafue_copper.csv").set_index("sample_id")
    assert split.lab_Cu_ppm.count() == 49 and split.raw_XRF_Cu_ppm.count() == 343
    assert (split.lab_Cu_ppm.isna() ^ split.raw_XRF_Cu_ppm.isna()).all()
    assert pd.isna(split.at["KAFUE-MUF3-40", "lab_Cu_ppm"])
    assert split.at["KAFUE-MUF3-40", "raw_XRF_Cu_ppm"] == 18817.12
    summary = json.loads((built / "summary.json").read_text())["missing_copper"]
    assert summary["published_calibrated_xrf_ppm"] == 12443.761456
    assert summary["lab_status"] == "not_reported" and summary["cause"] == "unknown"
    assert "estimate_ppm" not in summary and "likely_range_ppm" not in summary
    results = pd.read_parquet(built / "record" / "results.parquet")
    slag = results[results.sample_id.str.startswith("SLAG-")]
    assert len(slag) == 864 and slag.instrument.eq("not_stated").all()
