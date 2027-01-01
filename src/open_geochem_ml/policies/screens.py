"""
Look for signs that a table lost or altered a result before it got here.

A screen never removes or changes a value. It raises a flag for a person to check, because each
sign has an innocent explanation too.
"""

import pandas as pd

from open_geochem_ml.policies.policy import DEFAULT, Policy

COLUMNS = ["flag", "sample_id", "element", "batch_id", "method_code", "detail", "result_id"]
GROUP = ["batch_id", "element", "method_code"]


def screen(assays: pd.DataFrame, unmeasured: pd.DataFrame, policy: Policy = DEFAULT) -> pd.DataFrame:
    """Run every screen. Assays need value_ppm."""
    found = [*_below_own_limit(assays), *_lost_over_range(assays, unmeasured), *_mill_contamination(assays, policy)]
    return pd.DataFrame(found, columns=COLUMNS).sort_values(["flag", "result_id"], ignore_index=True)


def _below_own_limit(assays: pd.DataFrame) -> list[list]:
    """
    A measured value under the limit that the same batch reports with '<'. Often somebody replaced
    '<0.3' with half the limit, and the substitute now looks like a measurement.
    """
    limits = assays[assays["qualifier"] == "<"].groupby(GROUP)["value_ppm"].min().rename("limit")
    exact = assays[assays["qualifier"] == "="].join(limits, on=GROUP, how="inner")
    rows = []
    for r in exact[(exact["value_ppm"] < exact["limit"]) & (exact["value_ppm"] > 0)].itertuples():
        half = ", exactly half of it" if abs(r.value_ppm * 2 - r.limit) <= 1e-9 * r.limit else ""
        rows.append(["below_own_limit", r.sample_id, r.element, r.batch_id, r.method_code,
                     f"{r.value_ppm:g} ppm is below the batch limit of {r.limit:g} ppm{half}", r.assay_id])
    return rows


def _lost_over_range(assays: pd.DataFrame, unmeasured: pd.DataFrame) -> list[list]:
    """
    An empty cell where another method reads higher than in any sample that both methods measured.
    The likeliest sample to be over-range is the richest, and a dropped '>10000' leaves a blank.
    """
    blank = unmeasured[(unmeasured["status"] == "not_reported") & (unmeasured["raw_value"] == "")]
    exact = assays[assays["qualifier"] == "="]
    if blank.empty or exact.empty:
        return []
    best = exact.groupby(["element", "method_code", "sample_id"])["value_ppm"].max()
    methods = exact.groupby("element")["method_code"].unique()
    rows = []
    for key, cells in blank.groupby(GROUP):
        _, element, method = key
        measured = exact[(exact["batch_id"] == key[0]) & (exact["element"] == element) & (exact["method_code"] == method)]
        for other in methods.get(element, []):
            if other == method or measured.empty:
                continue
            readings = best[element, other]
            shared = readings[readings.index.isin(measured["sample_id"])]
            if len(shared) < MIN_SHARED:
                continue
            for r in cells[cells["sample_id"].isin(readings.index)].itertuples():
                value = readings[r.sample_id]
                if value > shared.max():
                    rows.append(["possible_lost_over_range", r.sample_id, element, r.batch_id, method,
                                 f"blank, but {other} reads {value:g} ppm, above all {len(shared)} samples measured both ways. "
                                 f"Highest {method} result is {measured['value_ppm'].max():g} ppm", r.assay_id])
    return rows


MIN_SHARED = 10


def _mill_contamination(assays: pd.DataFrame, policy: Policy) -> list[list]:
    """
    High tungsten beside cobalt. Tungsten carbide grinding bowls are bound with cobalt and shed both,
    so the cobalt may partly be the bowl. Real tungsten mineralisation gives the same sign.
    """
    exact = assays[assays["qualifier"] == "="]
    tungsten = exact[exact["element"] == "W"].groupby("sample_id")["value_ppm"].max()
    high = tungsten[tungsten >= policy.mill_tungsten_ppm]
    rows = []
    for r in exact[(exact["element"] == "Co") & exact["sample_id"].isin(high.index)].itertuples():
        rows.append(["possible_mill_contamination", r.sample_id, "Co", r.batch_id, r.method_code,
                     f"{r.value_ppm:g} ppm Co with {high[r.sample_id]:g} ppm W. Ask what bowl the sample was ground in", r.assay_id])
    return rows
