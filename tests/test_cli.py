from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from typer.testing import CliRunner

from open_geochem_ml.cli import app

DATA = Path(__file__).resolve().parent.parent / "examples" / "synthetic"
run = CliRunner().invoke


def load(db: Path) -> None:
    args = ["ingest", "--db", str(db)]
    first = run(app, [*args, "--samples", str(DATA / "samples.csv"), "--methods", str(DATA / "methods.csv"), "--crms", str(DATA / "crms.csv"), "--blank-limits", str(DATA / "blank_limits.csv")])
    assert first.exit_code == 0, first.output
    for job, name, method in (("JOB1", "four_acid", "SYN-4A"), ("JOB2", "four_acid", "SYN-4A"), ("JOB3", "ore_grade", "SYN-OG"), ("JOB4", "aqua_regia", "SYN-AR")):
        res = run(app, [*args, "--assays", str(DATA / f"{job}_{name}.csv"), "--batch-id", job, "--method", method])
        assert res.exit_code == 0, res.output


def test_demo_runs_end_to_end_and_recovers_true_grades(tmp_path: Path) -> None:
    db, feats, clr = tmp_path / "d.duckdb", tmp_path / "f.parquet", tmp_path / "c.parquet"
    load(db)
    assert run(app, ["qaqc", "--db", str(db)]).exit_code == 2  # planted contaminated blank
    # The synthetic benchmark deliberately retains the planted failed control for diagnosis.
    safe = run(app, ["export", str(tmp_path / "safe.parquet"), "--db", str(db), "--project", "SYNTHETIC"])
    assert safe.exit_code == 0, safe.output
    assert gpd.read_parquet(tmp_path / "safe.parquet")["Cu_ppm"].notna().sum() == 120  # no ore-grade leftovers from the failed batch
    res = run(app, ["export", str(feats), "--db", str(db), "--project", "SYNTHETIC", "--failed-qaqc", "warn"])
    assert res.exit_code == 0, res.output
    truth = pd.read_csv(DATA / "truth.csv").set_index("sample_id")["Cu_ppm"]
    got = gpd.read_parquet(feats).set_index("sample_id")["Cu_ppm"]
    assert len(got) == len(truth) == 240
    assert (got[truth.index] / truth - 1).abs()[truth > 10000].max() < 0.10

    cmd = ["transform", str(feats), str(clr), "--elements", "Cu_ppm,Co_ppm,Fe_ppm"]
    assert run(app, cmd).exit_code == 1  # Fe has gaps
    assert run(app, [*cmd, "--missing", "drop"]).exit_code == 0
    out = gpd.read_parquet(clr).set_index("sample_id")
    assert out[["Cu_ppm_clr", "Co_ppm_clr", "Fe_ppm_clr"]].sum(axis=1).abs().max() < 1e-9
    assert (out["Cu_ppm"] == got[out.index]).all()  # reported grades are untouched
    assert "SYN-OG" in run(app, ["trace", truth.idxmax(), "--element", "Cu", "--db", str(db)]).output


def test_precision_reports_small_duplicate_sets_without_judging(tmp_path: Path) -> None:
    db = tmp_path / "d.duckdb"
    load(db)
    res = run(app, ["precision", "--db", str(db), "--element", "Cu"])
    assert res.exit_code == 0, res.output
    assert "4 pairs" in res.output and "0 failed" in res.output
    assert run(app, ["precision", "--db", str(db), "--edges", "a,b"]).exit_code == 1


@pytest.mark.parametrize("extra", [[], ["--batch-id", "B"], ["--method", "M"]])
def test_assays_need_batch_and_method(tmp_path: Path, extra: list[str]) -> None:
    res = run(app, ["ingest", "--db", str(tmp_path / "x.duckdb"), "--assays", str(DATA / "JOB1_four_acid.csv"), *extra])
    assert res.exit_code == 1


def test_lost_columns_are_announced(tmp_path: Path) -> None:
    lab = tmp_path / "lab.csv"
    lab.write_text("SampleID,Cu ppm,Depth_m,Zn\nS1,5,1,2\n", encoding="utf-8")
    res = run(app, ["ingest", "--db", str(tmp_path / "x.duckdb"), "--assays", str(lab), "--batch-id", "B", "--method", "M"])
    assert res.exit_code == 0
    assert "NOT loaded" in res.output and "Depth_m" in res.output


def test_soluble_and_total_copper_cannot_share_a_clr(tmp_path: Path) -> None:
    fake = tmp_path / "f.parquet"
    fake.write_text("x")
    res = run(app, ["transform", str(fake), str(tmp_path / "o.parquet"), "--elements", "Cu_ppm,CuAS_ppm"])
    assert res.exit_code == 1 and "twice" in res.output


def test_excluding_the_failed_demo_batch_does_not_enrich_it(tmp_path: Path) -> None:
    """JOB2 failed. Keeping only its ore-grade follow-ups raised the mean of those holes sevenfold."""
    db, feats = tmp_path / "d.duckdb", tmp_path / "f.parquet"
    load(db)
    res = run(app, ["export", str(feats), "--db", str(db), "--failed-qaqc", "exclude"])
    assert res.exit_code == 0 and "withheld" in res.output
    got = gpd.read_parquet(feats)
    job2 = got["hole_id"] > "SYN06"
    assert got.loc[job2, "Cu_ppm"].isna().all()
    assert got.loc[~job2, "Cu_ppm"].notna().all()
