import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from open_geochem_ml.assay_long import AssayRaw
from open_geochem_ml.desurvey import Survey
from open_geochem_ml.duckdb_store import GeochemStore
from open_geochem_ml.methods import AnalyticalMethod
from open_geochem_ml.qaqc import BlankLimit, CRMCertificate
from open_geochem_ml.sample_metadata import Sample

RANKS = {"MS61": (10, True), "OG62": (20, True), "MS41": (50, False)}


def sample(sid: str, **kw) -> Sample:
    base = dict(sample_id=sid, project_id="CB", sample_type="soil", latitude=-12.8124, longitude=28.2132)
    return Sample(**{**base, **kw})


def assay(sid: str, text: str, method: str = "MS61", element: str = "Cu", batch: str = "B1", rep: int = 1, unit: str = "ppm") -> AssayRaw:
    qual = text[0] if text[0] in "<>" else "="
    value = float(text.lstrip("<>"))
    return AssayRaw(
        assay_id=f"{batch}|{sid}|{element}|{method}|{rep}", sample_id=sid, batch_id=batch, method_code=method,
        element=element, raw_value=text, numeric_value=value, qualifier=qual, unit=unit, repeat_no=rep,
    )


def method(code: str, rank: int | None = None) -> AnalyticalMethod:
    default, total = RANKS[code]
    return AnalyticalMethod(
        method_code=code, lab_name="ALS", digestion_type="4_acid" if total else "aqua_regia",
        instrument="ICP-MS", rank_priority=rank or default, is_near_total=total,
    )


@pytest.fixture
def store(tmp_path):
    with GeochemStore(tmp_path / "t.duckdb") as s:
        s.upsert_methods([method(m) for m in RANKS])
        yield s


def export(store, tmp_path, **kw):
    res = store.export_ml_geoparquet(tmp_path / "f.parquet", **kw)
    return gpd.read_parquet(res.path).set_index("sample_id"), res


# 1. Export works with and without a project filter
@pytest.mark.parametrize("project", ["CB", None])
def test_export_with_and_without_project_filter(store, tmp_path, project) -> None:
    store.upsert_samples([sample("S1"), sample("X1", project_id="OTHER")])
    store.upsert_assays([assay("S1", "420"), assay("X1", "5")])
    gdf, _ = export(store, tmp_path, project_id=project)
    assert set(gdf.index) == ({"S1"} if project else {"S1", "X1"})
    assert gdf.crs.to_epsg() == 4326
    assert (gdf.geometry["S1"].x, gdf.geometry["S1"].y) == (28.2132, -12.8124)


def test_project_filter_is_not_sql(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "420")])
    with pytest.raises(ValueError, match="Nothing to export"):
        export(store, tmp_path, project_id="x' OR '1'='1")


# 2. Over-range and below-detection values give way to a method that measured them
def test_over_range_uses_ore_grade_method(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([assay("S1", ">10000"), assay("S1", "4.75", "OG62", batch="B2", unit="wt%"), assay("S2", ">10000")])
    gdf, res = export(store, tmp_path)
    assert gdf.loc["S1", "Cu_ppm"] == 47500
    assert gdf.loc["S1", "Cu_ppm_qual"] == "="
    assert gdf.loc["S2", "Cu_ppm_qual"] == ">"
    assert any("over-range" in w for w in res.warnings)


def test_below_detection_uses_more_sensitive_method(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "<5"), assay("S1", "2.1", "MS41", batch="B2")])
    assert export(store, tmp_path)[0].loc["S1", "Cu_ppm"] == 2.1


def test_contradictory_methods_are_flagged_not_hidden(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", ">10000"), assay("S1", "300", "MS41", batch="B2")])
    gdf, res = export(store, tmp_path, conflicts="warn")
    assert gdf.loc["S1", "Cu_ppm_qual"] == ">"
    assert any("contradictory" in w for w in res.warnings)


# 3. Method ranking
def test_priority_wins_regardless_of_load_order(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "250", "MS41")])
    store.upsert_assays([assay("S1", "420", "MS61", batch="B2")])
    assert export(store, tmp_path)[0].loc["S1", "Cu_ppm"] == 420


def test_unranked_or_tied_methods_stop_the_export(tmp_path) -> None:
    with GeochemStore(tmp_path / "u.duckdb") as s:
        s.upsert_samples([sample("S1")])
        s.upsert_assays([assay("S1", "250", "MS41"), assay("S1", "420", "MS61")])
        with pytest.raises(ValueError, match="no rank"):
            s.export_ml_geoparquet(tmp_path / "u.parquet")
        s.upsert_methods([method("MS41", 10), method("MS61", 10)])
        with pytest.raises(ValueError, match="equal ranks"):
            s.export_ml_geoparquet(tmp_path / "u.parquet")
        s.export_ml_geoparquet(tmp_path / "u.parquet", allow_unranked=True)


# 4. QA/QC
def qc_setup(store) -> None:
    store.upsert_samples([
        sample("S1"), sample("S2"),
        sample("STD", sample_type="crm", crm_id="C1", latitude=None, longitude=None),
        sample("BLK", sample_type="blank", latitude=None, longitude=None),
        sample("DUP", sample_type="duplicate", parent_sample_id="S1", latitude=None, longitude=None),
    ])
    store.upsert_certificates([CRMCertificate(crm_id="C1", element="Cu", certified_ppm=780, sd_ppm=25)])
    store.upsert_blank_limits([BlankLimit(element="Cu", max_ppm=10)])
    store.upsert_assays([
        assay("S1", "400"), assay("DUP", "410"), assay("STD", "790"), assay("BLK", "<1"),
        assay("S2", "300", batch="B2"), assay("BLK", "500", batch="B2"),
    ])


def test_qc_samples_are_judged_and_kept_out_of_features(store, tmp_path) -> None:
    qc_setup(store)
    res = store.run_qaqc().set_index(["batch_id", "qaqc_type"])["pass_flag"]
    assert res["B1", "crm"] and res["B1", "blank"] and res["B1", "field_duplicate"]
    assert not res["B2", "blank"]
    gdf, out = export(store, tmp_path, failed_qaqc="warn")
    assert set(gdf.index) == {"S1", "S2"}
    assert any("failed QA/QC" in w for w in out.warnings)


def test_crm_beyond_two_sd_passes_with_a_warning(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("STD", sample_type="crm", crm_id="C1", latitude=None, longitude=None)])
    store.upsert_certificates([CRMCertificate(crm_id="C1", element="Cu", certified_ppm=780, sd_ppm=25)])
    store.upsert_assays([assay("S1", "400"), assay("STD", "835")])  # z = 2.2
    res = store.run_qaqc().iloc[0]
    assert res["pass_flag"] and res["warn_flag"]
    _, out = export(store, tmp_path)
    assert any("beyond 2 SD" in w for w in out.warnings)
    assert out.audit["qaqc"]["crm_beyond_2sd"] == 1


def test_duplicate_pairs_come_from_the_store(store) -> None:
    qc_setup(store)
    pairs = store.duplicate_pairs()
    assert pairs[["sample_id", "parent_sample_id", "original_ppm", "duplicate_ppm"]].values.tolist() == [
        ["DUP", "S1", 400.0, 410.0]
    ]


def test_contaminated_blank_without_any_known_limit(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("BLK", sample_type="blank", latitude=None, longitude=None)])
    store.upsert_assays([assay("S1", "400"), assay("BLK", "500")])
    assert any("could not be judged" in w for w in export(store, tmp_path)[1].warnings)
    store.upsert_blank_limits([BlankLimit(element="Cu", max_ppm=10)])
    assert not store.run_qaqc()["pass_flag"][0]


def test_failed_batches_can_be_excluded(store, tmp_path) -> None:
    qc_setup(store)
    assert set(export(store, tmp_path, failed_qaqc="exclude")[0].index) == {"S1"}


def test_batches_without_qaqc_are_reported(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "1")])
    assert any("no usable QA/QC" in w for w in export(store, tmp_path)[1].warnings)


# 6. Detection limits travel with each value
def test_detection_limits_survive_export(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([assay("S1", "<0.05", element="Au"), assay("S2", "<0.005", element="Au", batch="B2")])
    gdf, _ = export(store, tmp_path)
    assert gdf["Au_ppm_qual"].tolist() == ["<", "<"]
    assert gdf.loc["S1", "Au_ppm_dl"] == 0.05
    assert gdf.loc["S2", "Au_ppm_dl"] == 0.005


# 7. Nothing disappears silently
def test_repeats_are_stored_and_averaged(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    assert store.upsert_assays([assay("S1", "400"), assay("S1", "900", rep=2)]).new == 2
    gdf, res = export(store, tmp_path)
    assert gdf.loc["S1", "Cu_ppm"] == 650
    assert "combined 2 repeats" in pd.read_csv(res.decisions_path).loc[0, "reason"]


def test_reload_is_idempotent_and_changes_are_counted(store) -> None:
    store.upsert_assays([assay("S1", "400")])
    again = store.upsert_assays([assay("S1", "400")])
    assert (again.new, again.changed, again.unchanged) == (0, 0, 1)
    assert store.upsert_assays([assay("S1", "500")]).changed == 1


def test_orphan_assays_are_reported(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "1"), assay("GHOST", "2")])
    assert any("GHOST" in w for w in export(store, tmp_path)[1].warnings)


def test_duplicate_keys_in_one_load_are_rejected(store) -> None:
    with pytest.raises(ValueError, match="Duplicate keys"):
        store.upsert_samples([sample("S1"), sample("S1")])


# Smaller points
def test_validation_group_and_spatial_layout(store, tmp_path) -> None:
    store.upsert_samples([
        sample("D1", sample_type="drill_core", hole_id="H1", from_m=0, to_m=2),
        sample("D2", sample_type="drill_core", hole_id="H1", from_m=2, to_m=4), sample("S1"),
    ])
    store.upsert_assays([assay(s, "5") for s in ("D1", "D2", "S1")])
    gdf, res = export(store, tmp_path)
    assert gdf.loc["D1", "cv_group"] == gdf.loc["D2", "cv_group"] == "H1"
    assert gdf.loc["S1", "cv_group"].startswith("cell_")
    assert "bbox" in gdf.columns or "covering" in str(__import__("pyarrow.parquet").parquet.read_schema(res.path).metadata)
    assert len(gpd.read_parquet(res.path, bbox=(28, -13, 29, -12))) == 3
    assert gpd.read_parquet(res.path, bbox=(0, 0, 1, 1)).empty


def test_mixed_units_share_one_column(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([assay("S1", "0.5", unit="wt%"), assay("S2", "5000000", unit="ppb")])
    gdf, _ = export(store, tmp_path)
    assert gdf["Cu_ppm"].tolist() == [5000, 5000]


def test_partial_and_total_digests_warn(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([assay("S1", "5"), assay("S2", "5", "MS41", batch="B2")])
    assert any("Partial and near-total" in w for w in export(store, tmp_path)[1].warnings)


def test_trace_and_audit(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", ">10000"), assay("S1", "4.75", "OG62", batch="B2", unit="wt%")])
    assert store.trace("S1", "Cu")["raw_value"].tolist() == [">10000", "4.75"]
    audit = json.loads(export(store, tmp_path)[1].audit_path.read_text())
    assert audit["methods_used"] == {"Cu": {"OG62": 1}}


def test_old_database_is_refused(tmp_path) -> None:
    import duckdb

    path = tmp_path / "old.duckdb"
    with duckdb.connect(str(path)) as con:
        con.execute("CREATE TABLE assays_raw (assay_id VARCHAR)")
    with pytest.raises(RuntimeError, match="version 0.1"):
        GeochemStore(path)


def test_twenty_thousand_assays_load_quickly(store) -> None:
    import time

    items = [assay(f"S{i}", "1", element=e) for i in range(2500) for e in ("Cu", "Co", "Fe", "Ni", "Zn", "Pb", "As", "Au")]
    start = time.perf_counter()
    assert store.upsert_assays(items).new == 20000
    assert time.perf_counter() - start < 15
    assert np.isclose(store.con.execute("SELECT sum(numeric_value) FROM assays_raw").fetchone()[0], 20000)


# 8. Failed batches, re-assays and repeats
def _blank(store, sid: str) -> None:
    store.upsert_samples([sample(sid, sample_type="blank", latitude=None, longitude=None)])
    store.upsert_blank_limits([BlankLimit(element="Cu", max_ppm=10)])


@pytest.mark.parametrize("policy", ["warn", "exclude"])
def test_reassay_replaces_a_failed_result_and_is_not_averaged(store, tmp_path, policy) -> None:
    store.upsert_samples([sample("S1")])
    _blank(store, "K1")
    _blank(store, "K2")
    store.upsert_assays([
        assay("S1", "500", batch="BAD"), assay("K1", "400", batch="BAD"),
        assay("S1", "100", batch="GOOD"), assay("K2", "1", batch="GOOD"),
    ])
    gdf, res = export(store, tmp_path, failed_qaqc=policy)
    assert gdf.loc["S1", "Cu_ppm"] == 100
    assert gdf.loc["S1", "Cu_ppm_qaqc"] == "passed"
    assert any("replaced by a re-assay" in w for w in res.warnings)


def test_follow_ups_alone_do_not_stand_in_for_a_failed_batch(store, tmp_path) -> None:
    store.upsert_samples([sample("LOW"), sample("HIGH"), sample("OTHER")])
    _blank(store, "K1")
    store.upsert_assays([
        assay("LOW", "50", batch="BAD"), assay("HIGH", ">10000", batch="BAD"), assay("K1", "400", batch="BAD"),
        assay("HIGH", "3.0", "OG62", batch="OG", unit="wt%"), assay("OTHER", "70", batch="B3"),
    ])
    kept, _ = export(store, tmp_path, failed_qaqc="warn")
    assert kept.loc["HIGH", ["Cu_ppm", "Cu_ppm_qaqc"]].tolist() == [30000, "not_checked"]
    assert kept.loc["LOW", "Cu_ppm_qaqc"] == "failed"
    gdf, res = export(store, tmp_path, failed_qaqc="exclude")
    assert set(gdf.index) == {"OTHER"}
    assert res.audit["assays_removed_by_qaqc"] == {"replaced": 0, "excluded": 2, "withheld": 1}


def test_failed_lower_ranked_method_does_not_remove_a_good_result(store, tmp_path) -> None:
    store.upsert_samples([sample("S1")])
    _blank(store, "K1")
    store.upsert_assays([assay("S1", "420"), assay("S1", "300", "MS41", batch="BAD"), assay("K1", "90", "MS41", batch="BAD")])
    assert export(store, tmp_path, failed_qaqc="exclude")[0].loc["S1", "Cu_ppm"] == 420


def test_partly_reassayed_batch_is_reported(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("S2")])
    _blank(store, "K1")
    store.upsert_assays([assay("S1", "5", batch="BAD"), assay("S2", "900", batch="BAD"), assay("K1", "90", batch="BAD"), assay("S2", "800", batch="RE")])
    assert any("Only 1 of 2" in w for w in export(store, tmp_path, failed_qaqc="exclude")[1].warnings)


def test_repeats_across_the_upper_limit_stay_a_lower_bound(store, tmp_path) -> None:
    store.upsert_samples([sample("S1"), sample("S2"), sample("S3")])
    store.upsert_assays([
        assay("S1", "9950"), assay("S1", ">10000", rep=2), assay("S1", "1.3", "OG62", batch="B2", unit="wt%"),
        assay("S2", "9950"), assay("S2", ">10000", rep=2),
        assay("S3", "300"), assay("S3", ">10000", rep=2),
    ])
    gdf, res = export(store, tmp_path, conflicts="warn")
    assert gdf.loc["S1", "Cu_ppm"] == 13000
    assert gdf.loc["S2", ["Cu_ppm", "Cu_ppm_qual"]].tolist() == [9975, ">"]
    reasons = pd.read_csv(res.decisions_path).set_index("sample_id")["reason"]
    assert "CONFLICT" in reasons["S3"] and "CONFLICT" not in reasons["S2"]


@pytest.mark.parametrize(("pairs", "bad", "failed"), [(20, 1, False), (20, 3, True), (5, 3, False)])
def test_duplicates_fail_a_batch_only_as_a_set(store, tmp_path, pairs, bad, failed) -> None:
    for i in range(pairs):
        store.upsert_samples([sample(f"S{i}"), sample(f"D{i}", sample_type="pulp_duplicate", parent_sample_id=f"S{i}", latitude=None, longitude=None)])
        store.upsert_assays([assay(f"S{i}", "1000"), assay(f"D{i}", "1200" if i < bad else "1000")])
    _, res = export(store, tmp_path, failed_qaqc="warn")
    assert bool(res.audit["failed_batches"]) is failed
    assert any("without failing the batch" in w for w in res.warnings) is not failed


def test_sample_id_cannot_move_between_projects(store) -> None:
    store.upsert_samples([sample("S1")])
    with pytest.raises(ValueError, match="another project"):
        store.upsert_samples([sample("S1", project_id="OTHER")])
    assert store.con.execute("SELECT project_id FROM samples").fetchall() == [("CB",)]


def test_acid_soluble_copper_is_separate_and_checked(store, tmp_path) -> None:
    store.upsert_samples([sample("OXIDE"), sample("WRONG")])
    store.upsert_assays([
        assay("OXIDE", "20000"), assay("OXIDE", "18000", element="CuAS"),
        assay("WRONG", "1000"), assay("WRONG", "1500", element="CuAS"),
    ])
    gdf, res = export(store, tmp_path)
    assert gdf.loc["OXIDE", ["Cu_ppm", "CuAS_ppm", "Cu_acid_soluble_ratio"]].tolist() == [20000, 18000, 0.9]
    assert any("more acid-soluble than total" in w for w in res.warnings)


def test_intervals_follow_the_surveyed_hole(store, tmp_path) -> None:
    drill = dict(sample_type="drill_core", latitude=0.0, longitude=27.0, elevation_m=1000, from_m=99, to_m=101)
    store.upsert_samples([sample("A", hole_id="H1", **drill), sample("B", hole_id="H2", **drill)])
    store.upsert_surveys([Survey(hole_id="H1", depth_m=0, azimuth_deg=90, dip_deg=-30)])
    store.upsert_assays([assay("A", "5"), assay("B", "5")])
    gdf, res = export(store, tmp_path)
    assert gdf.loc["A", "mid_elev_m"] == pytest.approx(950)
    assert (gdf.geometry["A"].x - 27.0) * 111_320 == pytest.approx(100 * np.cos(np.radians(30)), rel=1e-6)
    assert gdf.loc["B", "mid_elev_m"] == pytest.approx(900)
    assert any("no downhole survey" in w and "H2" in w for w in res.warnings)


# 9. Bounds, conflicts and export policies
@pytest.mark.parametrize("text,expected", [("<100", None), ("<10", True), (">10", False), (">5", None)])
def test_censored_blank_only_passes_when_bound_proves_compliance(store, text, expected):
    store.upsert_samples([sample("BLK", sample_type="blank", latitude=None, longitude=None)])
    store.upsert_blank_limits([BlankLimit(element="Cu", max_ppm=10)])
    store.upsert_assays([assay("BLK", text)])
    actual = store.run_qaqc().iloc[0]["pass_flag"]
    assert pd.isna(actual) if expected is None else bool(actual) is expected


@pytest.mark.parametrize("same_method", [True, False])
def test_incompatible_bounds_are_quarantined(store, tmp_path, same_method):
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([
        assay("S1", ">500"),
        assay("S1", "<100", "MS61" if same_method else "OG62", batch="B2"),
        assay("S2", "10"),
    ])
    gdf, out = export(store, tmp_path)
    assert set(gdf.index) == {"S2"}
    evidence = pd.read_csv(out.decisions_path).set_index("sample_id")
    assert "CONFLICT" in evidence.loc["S1", "reason"]
    assert not evidence.loc["S1", "included_in_features"]


def test_compatible_bounds_are_not_conflicts(store, tmp_path):
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", ">100"), assay("S1", "<500", batch="B2")])
    gdf, out = export(store, tmp_path)
    assert gdf.loc["S1", "Cu_ppm"] == 100
    assert gdf.loc["S1", "Cu_ppm_qual"] == ">"
    assert out.audit["conflicting_values"] == 0


def test_cross_project_sample_id_collision_refused_atomically(store):
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "5")])
    with pytest.raises(ValueError, match="another project"):
        store.upsert_samples([sample("S1", project_id="OTHER"), sample("X1", project_id="OTHER")])
    assert store.con.execute("SELECT sample_id, project_id FROM samples").fetchall() == [("S1", "CB")]
    assert store.trace("S1").iloc[0]["numeric_value"] == 5
    assert store.upsert_samples([sample("OTHER-S1", project_id="OTHER")]).new == 1


def test_default_excludes_failed_qaqc_and_require_pass_checks_element(store, tmp_path):
    qc_setup(store)
    store.upsert_assays([assay("S1", "5", element="Au")])
    gdf, out = export(store, tmp_path)
    assert set(gdf.index) == {"S1"}
    assert out.audit["assays_removed_by_qaqc"]["excluded"] == 1
    assert "B1/Au/MS61" in out.audit["unverified_qaqc_combinations"]
    strict, _ = export(store, tmp_path, failed_qaqc="require-pass")
    assert "Au_ppm" not in strict
    assert strict.loc["S1", "Cu_ppm"] == 400


def test_exact_value_inconsistent_with_bound_is_excluded(store, tmp_path):
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([
        assay("S1", "100"), assay("S1", ">500", "OG62", batch="B2"), assay("S2", "7")
    ])
    gdf, result = export(store, tmp_path)
    assert set(gdf.index) == {"S2"}
    assert result.audit["conflicting_values"] == 1


def test_all_conflicts_do_not_overwrite_previous_export(store, tmp_path):
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "100")])
    _, previous = export(store, tmp_path)
    old_parquet, old_decisions = previous.path.read_bytes(), previous.decisions_path.read_bytes()
    store.upsert_assays([assay("S1", ">500", "OG62", batch="B2")])
    with pytest.raises(ValueError, match="Nothing to export after excluding contradictory"):
        export(store, tmp_path)
    assert previous.path.read_bytes() == old_parquet
    assert previous.decisions_path.read_bytes() == old_decisions
    assert (tmp_path / "f.conflicts.csv").exists()


@pytest.mark.parametrize("low_rank", [False, True])
def test_partial_digest_below_detection_does_not_veto_near_total(store, tmp_path, low_rank):
    if low_rank:  # the partial digest is preferred, but its '<' still says little about the total
        store.upsert_methods([method("MS41", 1)])
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", "6"), assay("S1", "<5", "MS41", batch="B2")])
    gdf, out = export(store, tmp_path)
    assert (gdf.loc["S1", "Cu_ppm"], gdf.loc["S1", "Cu_ppm_qual"]) == (6, "=")
    assert out.audit["conflicting_values"] == 0
    assert "partial digest set aside" in pd.read_csv(out.decisions_path).loc[0, "reason"]


def test_two_near_total_methods_can_still_conflict_below_detection(store, tmp_path):
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([assay("S1", "6"), assay("S1", "<5", "OG62", batch="B2"), assay("S2", "7")])
    assert set(export(store, tmp_path)[0].index) == {"S2"}


@pytest.mark.parametrize("ore_grade,kept", [("9990", True), ("9000", True), ("8900", False)])
def test_value_close_to_an_over_range_limit_is_noise(store, tmp_path, ore_grade, kept):
    store.upsert_samples([sample("S1"), sample("S2")])
    store.upsert_assays([assay("S1", ">10000"), assay("S1", ore_grade, "OG62", batch="B2"), assay("S2", "7")])
    gdf, _ = export(store, tmp_path)
    assert ("S1" in gdf.index) is kept
    if kept:
        assert gdf.loc["S1", "Cu_ppm"] == float(ore_grade)


def test_failed_duplicate_warns_without_dropping_the_batch(store, tmp_path):
    store.upsert_samples([
        sample("S1"), sample("S2"),
        sample("DUP", sample_type="duplicate", parent_sample_id="S1", latitude=None, longitude=None),
    ])
    store.upsert_assays([assay("S1", "100"), assay("S2", "200"), assay("DUP", "140")])
    gdf, out = export(store, tmp_path)
    assert set(gdf.index) == {"S1", "S2"}
    assert out.audit["failed_duplicate_combinations"] == ["B1/Cu/MS61"]
    assert any("Duplicates failed" in w for w in out.warnings)
    with pytest.raises(ValueError, match="Nothing to export"):
        export(store, tmp_path, failed_qaqc="require-pass")


def test_require_pass_drops_failed_duplicate_even_when_blank_passes(store, tmp_path):
    qc_setup(store)
    store.upsert_assays([assay("DUP", "900"), assay("S2", "300", batch="B3"), assay("BLK", "<1", batch="B3")])
    assert set(export(store, tmp_path)[0].index) == {"S1", "S2"}
    assert set(export(store, tmp_path, failed_qaqc="require-pass")[0].index) == {"S2"}


def test_detection_limit_falls_back_to_other_batches(store):
    store.upsert_samples([
        sample("S1"), sample("S3"),
        sample("DUP", sample_type="pulp_duplicate", parent_sample_id="S1", latitude=None, longitude=None),
    ])
    store.upsert_assays([assay("S1", "2"), assay("DUP", "3"), assay("S3", "<1", batch="B2")])
    res = store.run_qaqc().iloc[0]
    assert res["lower_dl"] == 1 and res["pass_flag"]


def test_blank_is_not_judged_by_its_own_detection_limit(store):
    store.upsert_samples([sample("BLK", sample_type="blank", latitude=None, longitude=None)])
    store.upsert_assays([assay("BLK", "<100"), assay("BLK", "900", batch="B2")])
    res = store.run_qaqc().set_index("batch_id")["pass_flag"]
    assert pd.isna(res["B1"])
    assert res["B2"] == False  # noqa: E712  a measured blank is still held to 5 detection limits


def test_exclusions_that_shift_grades_are_reported(store, tmp_path):
    qc_setup(store)
    _, out = export(store, tmp_path)
    assert out.audit["grade_shift"]["Cu"]["mean_before"] == 350
    assert out.audit["grade_shift"]["Cu"]["mean_after"] == 400
    assert any("grade distribution" in w for w in out.warnings)
    _, kept = export(store, tmp_path, failed_qaqc="warn")
    assert kept.audit["grade_shift"] == {}


def test_many_failed_field_duplicates_do_not_fail_the_laboratory_batch(store, tmp_path):
    for i in range(20):
        store.upsert_samples([sample(f"S{i}"), sample(f"D{i}", sample_type="duplicate", parent_sample_id=f"S{i}", latitude=None, longitude=None)])
        store.upsert_assays([assay(f"S{i}", "1000"), assay(f"D{i}", "2000")])
    gdf, res = export(store, tmp_path)
    assert len(gdf) == 20 and res.audit["failed_batches"] == []
    assert res.audit["failed_duplicate_combinations"] == ["B1/Cu/MS61"]


def test_require_pass_also_withholds_follow_ups(store, tmp_path):
    """The preferred batch is unproven and the ore-grade batch is proven: do not keep only the ore."""
    store.upsert_samples([sample("LOW"), sample("HIGH"), sample("GOOD"), sample("K", sample_type="blank", latitude=None, longitude=None)])
    store.upsert_blank_limits([BlankLimit(element="Cu", max_ppm=10)])
    store.upsert_assays([
        assay("LOW", "50"), assay("HIGH", ">10000"), assay("HIGH", "30000", "OG62", batch="OG"), assay("K", "1", "OG62", batch="OG"),
        assay("GOOD", "80", batch="B3"), assay("K", "1", batch="B3"),
    ])
    assert set(export(store, tmp_path, failed_qaqc="require-pass")[0].index) == {"GOOD"}


def test_measured_repeat_above_an_older_limit_is_used(store, tmp_path):
    store.upsert_samples([sample("S1")])
    store.upsert_assays([assay("S1", ">10000"), assay("S1", "12000", batch="B2")])
    gdf, _ = export(store, tmp_path)
    assert gdf.loc["S1", ["Cu_ppm", "Cu_ppm_qual"]].tolist() == [12000, "="]
