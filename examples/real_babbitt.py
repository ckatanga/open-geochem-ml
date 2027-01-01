"""
Run the whole pipeline on real drillholes: the Babbitt copper-nickel deposit, Minnesota.

Files are downloaded from a fixed commit of PyGSLIB (MIT licence), which uses them as tutorial
data, and checked against known hashes. They are not copied into this repository.

    python -m pip install -e ".[real-data]"
    python examples/real_babbitt.py

Assumptions, none of which the source states outright:
- Distances are in feet (the tutorial says samples are mostly 10 ft long) and grades in percent.
- Coordinates are Minnesota State Plane North, NAD27, in US survey feet (EPSG:26791). They fall at
  Babbitt under that system. The model only uses relative positions, so it does not depend on this.
- Positive dips point down, so the sign is flipped.
"""

import hashlib
import json
import subprocess
import sys
import urllib.request
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "real-data" / "babbitt", ROOT / "output" / "babbitt"
SOURCE = (
    "https://raw.githubusercontent.com/opengeostat/pygslib/"
    "c26c3bff20c7cc16583c94fb850e17600b9a610d/doc/source/Tutorial_1/Babbitt/"
)
HASHES = {
    "assay_BABBITT.csv": "121956eb0e158af5d6c13e66ea1d57b66bee36e9577c20d80b624b1a88140f2f",
    "collar_BABBITT.csv": "2dbce5d751c283d0d71d9fc2afbebace62d74d6e3db2c92af9cbcac7b7f62c32",
    "survey_BABBITT.csv": "5f41cfaf7adf4cdd7f9652e2db6d53520c5565489123ff6cec0fc0cf6a300c09",
}
FEET = 0.3048
CUTOFF_PPM = 5000  # 0.5% Cu
CAP_PPM = 10000  # the usual upper limit of a four-acid ICP package


def fetch(base: str, hashes: dict[str, str], folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in hashes.items():
        path = folder / name
        if not path.exists():
            with urllib.request.urlopen(base + name, timeout=120) as reply:
                path.write_bytes(reply.read())
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"{path} does not match its published hash. Delete it and try again.")


def run(*args: object) -> None:
    print("\n$ geochem-ml", *[Path(a).name if isinstance(a, Path) else a for a in args], flush=True)
    subprocess.run([sys.executable, "-m", "open_geochem_ml", *map(str, args)], check=True)


def prepare() -> None:
    text = {"BHID": str}
    assay, collar, survey = (pd.read_csv(DATA / f"{n}_BABBITT.csv", dtype=text) for n in ("assay", "collar", "survey"))
    assay = assay.dropna(subset=["CU", "NI", "S"], how="all").reset_index(drop=True)
    points = gpd.GeoSeries(gpd.points_from_xy(collar["XCOLLAR"], collar["YCOLLAR"]), crs="EPSG:26791").to_crs(4326)
    collar = collar.assign(latitude=points.y.to_numpy(), longitude=points.x.to_numpy(), elevation_m=collar["ZCOLLAR"] * FEET)
    assay["sample_id"] = assay["BHID"] + "_" + assay["FROM"].map("{:g}".format)
    rows = assay.merge(collar, on="BHID", how="left", validate="many_to_one")
    pd.DataFrame({
        "sample_id": rows["sample_id"], "project_id": "BABBITT", "sample_type": "drill_core",
        "latitude": rows["latitude"], "longitude": rows["longitude"], "elevation_m": rows["elevation_m"],
        "hole_id": rows["BHID"], "from_m": (rows["FROM"] * FEET).round(4), "to_m": (rows["TO"] * FEET).round(4),
    }).to_csv(DATA / "samples.csv", index=False)
    # The source stores 32-bit numbers, so 0.03 appears as 0.0299999993. Four decimals undo that.
    lab = assay[["sample_id", "CU", "NI", "S"]].round(4)
    lab.columns = ["SampleID", "Cu_%", "Ni_%", "S_%"]
    lab.to_csv(DATA / "assays.csv", index=False)
    pd.DataFrame({
        "hole_id": survey["BHID"], "depth_m": (survey["AT"] * FEET).round(4),
        "azimuth_deg": survey["AZ"], "dip_deg": -survey["DIP"],
    }).to_csv(DATA / "surveys.csv", index=False)


def capping_loss(table: pd.DataFrame) -> dict[str, float]:
    """What a 1% Cu upper limit would do to these real grades if limits were stored as values."""
    grade = table["Cu_ppm"]
    length = table["to_m"] - table["from_m"]
    rich = grade > CAP_PPM
    capped = grade.clip(upper=CAP_PPM)
    metal, kept = (grade * length).sum(), (capped * length).sum()
    return {
        "intervals_above_1pct": int(rich.sum()), "share_of_intervals": float(rich.mean()),
        "max_cu_pct": float(grade.max() / 1e4),
        "median_error_above_1pct": float((1 - CAP_PPM / grade[rich]).median()),
        "mean_grade_above_1pct": float(np.average(grade[rich], weights=length[rich]) / 1e4),
        "mean_grade_all_pct": float(metal / length.sum() / 1e4),
        "contained_copper_lost": float(1 - kept / metal),
    }


def main() -> None:
    fetch(SOURCE, HASHES, DATA)
    prepare()
    OUT.mkdir(parents=True, exist_ok=True)
    db = OUT / "babbitt.duckdb"
    db.unlink(missing_ok=True)
    run("ingest", "--db", db, "--samples", DATA / "samples.csv", "--surveys", DATA / "surveys.csv")
    run("ingest", "--db", db, "--assays", DATA / "assays.csv", "--batch-id", "BABBITT", "--method", "UNKNOWN")
    run("export", OUT / "features.parquet", "--db", db)
    run("record", OUT / "record", "--db", db, "--licence", "MIT (PyGSLIB tutorial data)", "--confidentiality", "public")
    run("validate", OUT / "record", "--sources", DATA)
    loss = capping_loss(gpd.read_parquet(OUT / "features.parquet").dropna(subset=["Cu_ppm"]))
    print("\nEffect of a 1% Cu cap on real grades\n" + json.dumps(loss, indent=2))
    (OUT / "capping.json").write_text(json.dumps(loss, indent=2), encoding="utf-8")
    run("model", OUT / "features.parquet", "--target", "Cu_ppm", "--cutoff", CUTOFF_PPM, "--report", OUT / "model.json")


if __name__ == "__main__":
    main()
