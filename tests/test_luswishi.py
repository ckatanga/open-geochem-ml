"""Regression tests using the unmodified Luswishi Dome v1 files, offline."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import duckdb
import geopandas as gpd
import pandas as pd
import pytest

from open_geochem_ml.core.units import parse_header

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "examples" / "run_luswishi.py"
DATA = ROOT / "examples" / "luswishi"


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("case")
    subprocess.run([sys.executable, str(SCRIPT), "--out", str(out)], check=True)
    return out


def test_lab_headers_distinguish_chemical_species():
    assert parse_header("FUS-XRF_Fe2O3(T) (%)") == ("Fe2O3T", "wt%", "FUS-XRF")
    assert parse_header("Fe2O3 (%)")[0] == "Fe2O3"
    assert parse_header("Co3O4 (%)")[0] == "Co3O4"
    assert parse_header("CuO (%)")[0] != parse_header("Cu (%)")[0]


def test_all_reported_values_accounted_for(built):
    with duckdb.connect(str(built / "luswishi.duckdb"), read_only=True) as con:
        assert con.execute("SELECT count(*), count(assay_id) FROM source_results").fetchone() == (
            126,
            102,
        )
        assert con.execute("SELECT count(*) FROM samples").fetchone() == (6,)
        methods = con.execute(
            "SELECT method_code, count(*) FROM assays_raw GROUP BY method_code"
        ).fetchall()
        assert dict(methods) == {"FUS-XRF": 90, "TITR": 6, "GRAV": 6}
        assert con.execute("""
            SELECT count(*) FROM assays_raw a JOIN source_results s USING (assay_id)
            WHERE a.raw_value=s.raw_value AND a.method_code=s.method_code
              AND a.sample_id=s.sample_id AND a.element=s.element
        """).fetchone() == (102,)
        assert con.execute("""
            SELECT count(*) FROM assays_raw WHERE lower_dl IS NOT NULL
        """).fetchone() == (96,)
        assert con.execute("SELECT count(*) FROM qaqc_results").fetchone() == (0,)
    audit = json.loads((built / "features.audit.json").read_text(encoding="utf-8"))
    assert any("no usable QA/QC" in msg for msg in audit["warnings"])
    assert audit["coverage"] == {k: 6 for k in audit["coverage"]}
    assert len(audit["coverage"]) == 17


def test_copper_oxide_at_and_below_the_limit(built):
    df = pd.read_csv(built / "cuo.csv").set_index("sample_id")
    assert df.loc["D438", "cuo_wt_pct"] == "< 0.005"
    assert set(df.loc[df.qualifier == "<"].index) == {"D438", "D440", "D482"}
    assert df.loc["D490", "qualifier"] == "="
    assert df.loc["D490", "cuo_value_or_bound_ppm"] == 50
    assert df.loc["D452", "cuo_value_or_bound_ppm"] == 240
    assert df.loc["D452", "source_cell"] == "F11"
    assert df["cuo_limit_ppm"].eq(50).all()
    assert (built / "cuo.csv").read_text() == (DATA / "cuo.csv").read_text()


def test_geoparquet_keeps_depth_without_inventing_intervals(built):
    frame = gpd.read_parquet(built / "features.parquet").set_index("sample_id")
    assert frame.crs.to_epsg() == 4326
    assert frame.cv_group.nunique() == 4 and frame.cv_group.equals(frame.hole_id)
    assert set(frame.geometry_basis) == {"collar"}
    assert frame[["from_m", "to_m"]].isna().all().all()
    assert "Cu_ppm" not in frame and "CuO_ppm" in frame
    assert frame.loc["D438", "CuO_ppm_qual"] == "<"
    assert frame.loc["D490", "CuO_ppm_qual"] == "="
    assert frame.loc["D438", "CuO_ppm_dl"] == 50
    assert frame.loc["D472", "hole_id"] == "CL87"
    assert frame.loc["D472", "sample_depth_m"] == 92
    assert frame.loc["D490", "hole_id"] == "LCP-MUJI-DH0003"
    assert frame.loc["D490", "sample_depth_m"] == 171.1
    assert frame.loc["D482", "geometry"].x == pytest.approx(27.16182609)
    assert frame.loc["D482", "geometry"].y == pytest.approx(-12.42773673)
    points = json.loads((built / "collars.geojson").read_text())
    assert len(points["features"]) == 19
    assert sum(f["properties"]["whole_rock_samples"] for f in points["features"]) == 6


def test_log_ambiguities_remain_visible(built):
    logs = pd.read_csv(built / "lithology.csv")
    assert len(logs) == 270
    unresolved = logs[logs.hole_id.isna()]
    assert len(unresolved) == 25 and set(unresolved.log_id) == {"MP40", "CZC00D11"}
    assert logs.loc[logs.log_id == "ZNADD0001", "hole_id"].eq("ZNADD001").all()
    assert list(logs[logs.gap_m > 0].source_row) == [66, 179]
    assert len(logs[logs.overlap_m > 0]) == 8
    assert logs.loc[logs.source_row == 251, "overlap_m"].item() == 1.6
    review = pd.read_csv(built / "log_review.csv")
    assert review.match.value_counts().to_dict() == {"exact": 10, "format": 7, "unresolved": 2}
    assert review.end_minus_total_m.fillna(0).ne(0).sum() == 3


def test_mineral_measurements_are_separate(built):
    observations = pd.read_csv(built / "mineral_results.csv")
    assert len(observations) == 3158
    assert not observations.duplicated(["source_file", "sheet", "source_cell"]).any()
    assert not ((observations.sheet == "D452 Line") & (observations.source_column == "BJ")).any()
    assert observations.unit.isna().equals(observations.sheet == "Amphibole")
    assert "D485" in set(observations.sample_id)
    assert "D485" not in set(pd.read_csv(built / "sample_locations.csv").sample_id)


def test_refuse_modified_file_before_writing(tmp_path):
    source = tmp_path / "changed"
    shutil.copytree(DATA / "source", source)
    (source / "Drill logs.xlsx").write_bytes(b"not the pinned version")
    out = tmp_path / "out"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "--source", str(source), "--out", str(out)],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0 and "SHA-256 mismatch" in result.stderr
    assert not out.exists()


def test_inspector_skips_derived_and_empty_sheets(tmp_path):
    test = subprocess.run(
        [
            sys.executable,
            str(ROOT / "examples" / "inspect_lab_table.py"),
            str(DATA / "source" / "Whole rock geochemical data.xlsx"),
            "--out",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "102 values loaded, 0 empty, 0 refused" in test.stdout
    assert "Skipped ambiguous sheet" in test.stdout and "Skipped empty sheet" in test.stdout
    assert [p.name for p in tmp_path.iterdir()] == ["Raw_data.csv"]
    wide = pd.read_csv(tmp_path / "Raw_data.csv")
    assert len(wide) == 6
    assert {"TITR_FeO (%)", "GRAV_LOI (%)", "FUS-XRF_CuO (%)"} <= set(wide.columns)
