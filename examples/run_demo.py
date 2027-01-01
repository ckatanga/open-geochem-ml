"""Run the whole pipeline on the synthetic data and score it against the known true grades."""
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
DATA, OUT = ROOT / "examples" / "synthetic", ROOT / "output"


def run(*args: object, ok: tuple[int, ...] = (0,)) -> None:
    print("\n$ geochem-ml", *[Path(a).name if isinstance(a, Path) else a for a in args], flush=True)
    code = subprocess.run([sys.executable, "-m", "open_geochem_ml", *map(str, args)]).returncode
    if code not in ok:
        raise SystemExit(code)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    db = OUT / "demo.duckdb"
    db.unlink(missing_ok=True)
    run("ingest", "--db", db, "--samples", DATA / "samples.csv", "--methods", DATA / "methods.csv", "--crms", DATA / "crms.csv",
        "--blank-limits", DATA / "blank_limits.csv")
    for job, name, method in (("JOB1", "four_acid", "SYN-4A"), ("JOB2", "four_acid", "SYN-4A"),
                              ("JOB3", "ore_grade", "SYN-OG"), ("JOB4", "aqua_regia", "SYN-AR")):
        run("ingest", "--db", db, "--assays", DATA / f"{job}_{name}.csv", "--batch-id", job, "--method", method)
    run("qaqc", "--db", db, ok=(2,))  # the demo contains one contaminated blank
    run("export", OUT / "features.parquet", "--db", db, "--project", "SYNTHETIC")
    safe = gpd.read_parquet(OUT / "features.parquet")
    print(f"Default QC exclusion: {safe['Cu_ppm'].notna().sum()} of {len(safe)} intervals have a copper result.")
    # Diagnostic only: reproduce the synthetic benchmark without the planted QA/QC exclusion.
    run("export", OUT / "features_diagnostic.parquet", "--db", db, "--project", "SYNTHETIC", "--failed-qaqc", "warn")
    run("transform", OUT / "features.parquet", OUT / "features_clr.parquet",
        "--elements", "Cu_ppm,Co_ppm,Fe_ppm", "--missing", "drop")

    run("record", OUT / "record", "--db", db, "--licence", "MIT", "--confidentiality", "public")
    run("validate", OUT / "record", "--sources", DATA)

    truth = pd.read_csv(DATA / "truth.csv").set_index("sample_id")["Cu_ppm"]
    got = gpd.read_parquet(OUT / "features_diagnostic.parquet").set_index("sample_id")["Cu_ppm"]
    capped = got.clip(upper=10000)
    rich = truth[truth > 10000].index
    print(f"\nDiagnostic score (failed QC retained) against known copper grades ({len(rich)} samples above 1% Cu)")
    for label, values in (("Capped at 10,000 ppm", capped), ("This pipeline", got)):
        error = np.median(np.abs(values[rich] / truth[rich] - 1))
        print(f"  {label:<22} median error {error:6.1%}   mean grade {values[rich].mean() / 1e4:.2f}% Cu")
    print(f"  {'True':<22} {'':<20}   mean grade {truth[rich].mean() / 1e4:.2f}% Cu")


if __name__ == "__main__":
    main()
