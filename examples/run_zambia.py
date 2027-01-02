"""
Standardise two published Zambian datasets and report what a careful reader should question.

    python -m pip install -e ".[dev]"
    python examples/run_zambia.py

Both workbooks are kept in examples/zambia/source, unmodified, under CC BY 4.0. Sources, assumptions
and everything left out are listed in examples/zambia/README.md.
"""

import argparse
import hashlib
import json
from pathlib import Path

import pandas as pd

from open_geochem_ml.core.methods import AnalyticalMethod
from open_geochem_ml.core.samples import Sample
from open_geochem_ml.core.workbook import Layout, open_sheet, read_workbook
from open_geochem_ml.reproduce import save_record, validate_record
from open_geochem_ml.store import GeochemStore

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "zambia"
KAFUE, SLAG = "Babek et al.-JGE-Kafue-DATA.xlsx", "Ettler-SCIAF-Zambia-DATASET.xlsx"
HASHES = {
    KAFUE: "43b0565bab63ea4e9482b1dc74b4067dde5926e112e811497d0fabe54a59eaa8",
    SLAG: "f03c582c0007f37c3f80da34383229ce0f1ce7b528e07f4c34f62d726c2ae9d7",
}
LAYOUTS = {"kafue-icpms": KAFUE, "kafue-xrf": KAFUE, "kafue-sequential": KAFUE, "copperbelt-slags": SLAG}
LICENCE = "CC BY 4.0"
CORE_STEP_M = 0.05  # the cores were cut every 5 cm


def methods() -> list[AnalyticalMethod]:
    rows = pd.read_csv(DATA / "methods.csv", dtype=str).to_dict("records")
    return [AnalyticalMethod(**{k: v for k, v in r.items() if isinstance(v, str)}) for r in rows]


def describe(sample_ids: set[str]) -> list[Sample]:
    """River-core intervals take their position from the paper. Slag samples have none published."""
    sites = pd.read_csv(DATA / "sites.csv").set_index("id")
    out = []
    for sid in sorted(sample_ids):
        if sid.startswith("KAFUE-"):
            core, depth = sid.removeprefix("KAFUE-").rsplit("-", 1)
            top = int(depth) / 100
            out.append(Sample(
                sample_id=sid, project_id="KAFUE", sample_type="stream_sediment", hole_id=f"KAFUE-{core}", from_m=top,
                to_m=round(top + CORE_STEP_M, 2), latitude=sites.at[core, "latitude"], longitude=sites.at[core, "longitude"],
            ))
        else:
            out.append(Sample(sample_id=sid, project_id="SLAG", sample_type="process", lithology_code="SLAG"))
    return out


def load(store: GeochemStore) -> dict:
    parsed = {}
    for name, file in LAYOUTS.items():
        path = DATA / "source" / file
        if hashlib.sha256(path.read_bytes()).hexdigest() != HASHES[file]:
            raise SystemExit(f"{file} is not the published file.")
        parsed[name] = read_workbook(path, Layout.from_file(DATA / "layouts" / f"{name}.json"))
        if parsed[name].ignored_columns:
            raise SystemExit(f"{name}: undeclared columns {parsed[name].ignored_columns}")
    store.upsert_methods(methods())
    store.upsert_samples(describe({r.sample_id for p in parsed.values() for r in [*p.records, *p.unmeasured]}))
    for p in parsed.values():
        store.add_assays(p.records, p.unmeasured)
    return {
        name: {"results": len(p.records), "no_number": len(p.unmeasured), "unreadable": sum(u.status.value == "unreadable" for u in p.unmeasured),
               "samples": len({r.sample_id for r in [*p.records, *p.unmeasured]}), "repeats": p.repeats}
        for name, p in parsed.items()
    }


def pick(results: pd.DataFrame, analyte: str, method: str) -> pd.Series:
    rows = results[(results["analyte"] == analyte) & (results["method_code"] == method) & (results["qualifier"] == "=")]
    return rows.groupby("sample_id")["value_ppm"].first()


def copper_audit(out: Path, results: pd.DataFrame) -> dict:
    """Split the selected values and compare the blank with both published XRF columns."""
    cols = ["sample_id", "Cu_ppm", "Cu_ppm_qual", "Cu_ppm_method", "Cu_ppm_batch", "Cu_ppm_result_ids", "Cu_ppm_qaqc"]
    chosen = pd.read_parquet(out / "kafue.parquet", columns=cols).sort_values("sample_id")
    values = chosen.pop("Cu_ppm")
    for method, column in (("BV-GROUP-2", "lab_Cu_ppm"), ("XRF-RAW", "raw_XRF_Cu_ppm")):
        chosen[column] = values.where(chosen["Cu_ppm_method"] == method)
    chosen.to_csv(out / "kafue_copper.csv", index=False)

    sample = "KAFUE-MUF3-40"
    copper = results[results["analyte"] == "Cu"]
    lab = copper[copper["method_code"] == "BV-GROUP-2"].set_index("sample_id")
    raw = copper[copper["method_code"] == "XRF-RAW"]
    reading = raw.loc[raw["sample_id"] == sample, "value_ppm"].item()
    # Source hashes pin the row and the raw/calibrated column pair in this workbook.
    sheet = open_sheet(DATA / "source" / KAFUE, "Mag. Susc. and EDXRF data")
    try:
        calibrated = sheet["AK127"].value
    finally:
        sheet.parent.close()
    return {
        "sample": sample, "lab_status": lab.at[sample, "status"], "cause": "unknown",
        "xrf_ppm": reading, "published_calibrated_xrf_ppm": calibrated,
        "raw_xrf_rows": len(raw), "higher_raw_xrf_rows": int(raw["value_ppm"].gt(reading).sum()),
        "paired_samples": len(set(raw["sample_id"]) & set(lab["value_ppm"].dropna().index)),
        "selected_methods": chosen["Cu_ppm_method"].value_counts().to_dict(),
    }


def cobalt_check(results: pd.DataFrame) -> dict:
    """Compare bulk cobalt with the four leach steps, on samples that have both."""
    bulk, tungsten = pick(results, "Co", "BV-GROUP-1"), pick(results, "W", "BV-GROUP-1")
    steps = pd.concat([pick(results, f"Co_F{i}", f"SEQ-F{i}") for i in range(1, 5)], axis=1)
    both = bulk.index.intersection(steps.dropna().index)
    table = pd.DataFrame({"bulk_co": bulk[both], "leached_co": steps.loc[both].sum(axis=1).round(1), "w": tungsten[both]})
    return {"tungsten_min": tungsten.min(), "tungsten_median": tungsten.median(), "samples": len(tungsten), "pairs": table.reset_index().to_dict("records")}


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--out", type=Path, default=ROOT.parent / "output" / "zambia")
    out = args.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    db = out / "zambia.duckdb"
    db.unlink(missing_ok=True)
    with GeochemStore(db) as store:
        loaded = load(store)
        save_record(store, out / "record", licence=LICENCE, confidentiality="public")
        levels = validate_record(out / "record", DATA / "source")
        if not all(r.passed for r in levels):
            for r in levels:
                for line in (r.problems + r.notes)[:5]:
                    print(r.level, line)
            raise SystemExit(1)
        for project in ("KAFUE", "SLAG"):
            store.export_ml_geoparquet(out / f"{project.lower()}.parquet", project)
    results, flags = (pd.read_parquet(out / "record" / f"{t}.parquet") for t in ("results", "flags"))
    summary = {
        "loaded": loaded, "lab_cells": len(results), "conformance": {r.level: r.passed for r in levels},
        "flags": {k: int(v) for k, v in flags["flag"].value_counts().sort_index().items()},
        "missing_copper": copper_audit(out, results), "cobalt": cobalt_check(results),
        "slag_copper_max_ppm": float(results[results["sample_id"].str.startswith("SLAG") & (results["analyte"] == "Cu")]["value_ppm"].max()),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=float) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, default=float))


if __name__ == "__main__":
    main()
