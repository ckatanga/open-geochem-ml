"""
Run the duplicate and standard checks on real quality-control data: the Kola Project C-horizon soils.

The Kola Ecogeochemistry project (1993-1998, geological surveys of Finland and Norway with the
Central Kola Expedition) published 52 analytical duplicates, 49 field duplicates and 52 results on
one project standard. Files are downloaded from the StatDA R package (GPL-3) at a fixed commit and
are not copied into this repository.

    python -m pip install -e ".[real-data]"
    python examples/real_kola_qaqc.py

Values are in mg/kg. The package gives no certified values for the standard, so this run measures
its spread and drift around its own mean. It cannot say whether the laboratory was accurate.
"""

import numpy as np
import pandas as pd
import pyreadr
from real_babbitt import ROOT, fetch

from open_geochem_ml.policies.precision import duplicate_pairs, hard_by_grade, thompson_howarth

DATA, OUT = ROOT / "real-data" / "kola", ROOT / "output" / "kola"
SOURCE = "https://raw.githubusercontent.com/cran/StatDA/828bc95cda80edd448192fea1239e5d5e61982fd/data/"
HASHES = {
    "CHorANADUP.rda": "ba1ac7d346267382f6e41b4474ce107d128cd68df2d57761499803a40a98882d",
    "CHorFieldDUP.rda": "30b6a0eb8278123b1130947001512784bcc72b6504e2e9e4c9500aa78d701c6d",
    "CHorSTANDARD.rda": "aedb6740a04b4162fdb57f6d73eedcd52e01f13d1a1dd8d2efd127376cd67e33",
}
# Extractable elements well above detection. The source replaces '<' results with a fixed number,
# so elements with many results near detection cannot be used here.
ELEMENTS = ["Cu", "Ni", "Co", "Zn", "Cr", "Fe"]


def table(name: str) -> pd.DataFrame:
    return next(iter(pyreadr.read_r(str(DATA / f"{name}.rda")).values()))


def pairs_from(name: str, first: str, second: str, kind: str) -> pd.DataFrame:
    source = table(name)
    samples, assays = [], []
    for i, row in enumerate(source.to_dict("records")):
        parent, child = f"{kind}_{i}", f"{kind}_{i}_dup"
        samples += [(parent, "soil", None), (child, kind, parent)]
        assays += [
            (sid, e, "AR-ICP", "KOLA", "=", 1, float(row[f"{prefix}_{e}"]))
            for sid, prefix in ((parent, first), (child, second)) for e in ELEMENTS if pd.notna(row[f"{prefix}_{e}"])
        ]
    return duplicate_pairs(
        pd.DataFrame(assays, columns=["sample_id", "element", "method_code", "batch_id", "qualifier", "repeat_no", "value_ppm"]),
        pd.DataFrame(samples, columns=["sample_id", "sample_type", "parent_sample_id"]),
    )


def standard_summary() -> pd.DataFrame:
    source = table("CHorSTANDARD").sort_values("X.Loc")
    rows = []
    for e in ELEMENTS:
        v = source[e].dropna().to_numpy(dtype=float)
        z = (v - v.mean()) / v.std(ddof=1)
        half = len(v) // 2
        rows.append({
            "element": e, "n": len(v), "mean_ppm": v.mean(), "rsd": v.std(ddof=1) / v.mean(),
            "beyond_2sd": int((np.abs(z) > 2).sum()), "beyond_3sd": int((np.abs(z) > 3).sum()),
            "second_half_vs_first": v[half:].mean() / v[:half].mean() - 1,
        })
    return pd.DataFrame(rows)


def main() -> None:
    fetch(SOURCE, HASHES, DATA)
    OUT.mkdir(parents=True, exist_ok=True)
    pairs = pd.concat([
        pairs_from("CHorANADUP", "A1", "A2", "pulp_duplicate"), pairs_from("CHorFieldDUP", "F1", "F2", "duplicate"),
    ])
    hard = hard_by_grade(pairs, n_bins=1).drop(columns=["grade_bin"])
    fits = thompson_howarth(pairs)
    standard = standard_summary()
    for name, frame in (("hard", hard), ("thompson_howarth", fits), ("standard", standard)):
        frame.to_csv(OUT / f"{name}.csv", index=False)
        print(f"\n{name}\n{frame.round(3).to_string(index=False)}")


if __name__ == "__main__":
    main()
