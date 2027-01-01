"""The unmodified Zambian workbooks, offline, and the rules they taught."""

import json
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest
from openpyxl import Workbook
from test_storage import assay, sample

from open_geochem_ml.core.methods import AnalyticalMethod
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


def test_screens_find_the_lost_copper_and_the_half_limits(built) -> None:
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
    assert all(x.passed for x in validate_record(tmp_path / "r", lab))
    path = tmp_path / "r" / "results.parquet"
    f = pd.read_parquet(path)
    f.loc[f["analyte"] == "Cu", ["raw_value", "value_ppm"]] = ["1.6", 16000.0]
    f.to_parquet(path, index=False)
    from open_geochem_ml.core.conformance import check_preserved

    assert "file has '1.5', record has '1.6'" in check_preserved({"results": f}, lab).problems[0]


def test_lost_over_range_needs_enough_shared_samples() -> None:
    rows = [assay(f"S{i}", str(100 * i), batch="L") for i in range(1, 12)] + [assay(f"S{i}", str(120 * i), "MS41", batch="X") for i in range(1, 13)]
    a = to_ppm(pd.DataFrame([r.model_dump(mode="json") for r in rows]))
    blank = pd.DataFrame([{"assay_id": "b", "sample_id": "S12", "batch_id": "L", "element": "Cu", "method_code": "MS61", "raw_value": "", "status": "not_reported"}])
    assert screen(a, blank)["flag"].tolist() == ["possible_lost_over_range"]
    assert screen(a[~a["sample_id"].isin([f"S{i}" for i in range(1, 6)])], blank).empty
    assert screen(a, blank.assign(raw_value="NSS")).empty
