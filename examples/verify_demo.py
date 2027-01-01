"""Check the bundled copper example without a database or a geospatial runtime."""

import csv
from pathlib import Path

import numpy as np
import pandas as pd
from pydantic import BaseModel

from open_geochem_ml.core.lab_csv import parse_lab_csv
from open_geochem_ml.core.methods import AnalyticalMethod
from open_geochem_ml.core.samples import Sample
from open_geochem_ml.policies.checks import evaluate
from open_geochem_ml.policies.qaqc import BlankLimit, CRMCertificate
from open_geochem_ml.policies.resolve import resolve, to_ppm

DATA = Path(__file__).resolve().parent / "synthetic"


def metadata(name: str, schema: type[BaseModel]) -> pd.DataFrame:
    with (DATA / name).open(encoding="utf-8", newline="") as source:
        records = [
            schema(**{k: v for k, v in row.items() if v}).model_dump(mode="json")
            for row in csv.DictReader(source)
        ]
    return pd.DataFrame(records)


def main() -> None:
    samples = metadata("samples.csv", Sample)
    methods = metadata("methods.csv", AnalyticalMethod)
    certs = metadata("crms.csv", CRMCertificate)
    limits = metadata("blank_limits.csv", BlankLimit)
    assays = []
    for batch, lab, method in [
        ("JOB1", "four_acid", "SYN-4A"),
        ("JOB2", "four_acid", "SYN-4A"),
        ("JOB3", "ore_grade", "SYN-OG"),
        ("JOB4", "aqua_regia", "SYN-AR"),
    ]:
        parsed = parse_lab_csv(DATA / f"{batch}_{lab}.csv", batch, method)
        if parsed.errors or parsed.ignored_columns or parsed.missing_unit_columns:
            raise ValueError(f"Unexpected issues parsing {batch}: {parsed.errors[:3]}")
        assays.extend(record.model_dump(mode="json") for record in parsed.records)

    raw = pd.DataFrame(assays)
    qc = evaluate(to_ppm(raw), samples, certs, limits)
    failures = [(q.sample_id, q.element) for q in qc if q.pass_flag is False]
    if failures != [("JOB2_BLK", "Cu")]:
        raise ValueError(f"Expected only the planted copper blank failure, got {failures}")
    print(f"{len(raw)} assays, {len(qc)} control checks, expected failure: {failures[0]}")

    # The demo keeps failed batches with a warning. Exclude controls from the benchmark.
    core = samples[samples.sample_type == "drill_core"]
    decisions = resolve(raw[raw.sample_id.isin(core.sample_id)], methods)
    copper = decisions[decisions.element == "Cu"].set_index("sample_id")
    truth = pd.read_csv(DATA / "truth.csv").set_index("sample_id").Cu_ppm
    if len(core) != 240 or core.hole_id.nunique() != 12 or len(copper) != len(core):
        raise ValueError("Expected one copper result for each of 240 intervals in 12 holes")
    if set(truth.index) != set(copper.index) or not copper.index.is_unique:
        raise ValueError("Copper results and reference intervals do not match")

    comparison = copper.loc[truth[truth > 10000].index].copy()
    comparison["true_ppm"] = truth.loc[comparison.index]
    comparison["capped_ppm"] = comparison.value_ppm.clip(upper=10000)
    comparison = comparison.sort_values("true_ppm")
    if len(comparison) != 28 or not comparison.qualifier.eq("=").all():
        raise ValueError("Expected 28 measured copper values above the reference threshold")
    for col, expected in [("capped_ppm", 46.5), ("value_ppm", 0.8)]:
        error = (comparison[col] / comparison.true_ppm - 1).abs().median() * 100
        if not np.isclose(error, expected, atol=0.05):
            raise ValueError(f"Unexpected median absolute percentage error for {col}: {error}")
        print(f"{col}: median absolute percentage error {error:.1f}%, "
              f"mean grade {comparison[col].mean() / 10000:.2f}% Cu")
    print(f"Reference mean {comparison.true_ppm.mean() / 10000:.2f}% Cu")
    print(comparison.method_code.value_counts().to_dict())
    cols = ["true_ppm", "capped_ppm", "value_ppm", "method_code", "batch_id", "reason"]
    snapshot = DATA / "copper-benchmark.csv"
    generated = comparison[cols].to_csv(float_format="%.2f", lineterminator="\n")
    if generated != snapshot.read_text(encoding="utf-8"):
        raise ValueError("Resolved results differ from copper-benchmark.csv")
    print("Verified the synthetic copper benchmark.")


if __name__ == "__main__":
    main()
