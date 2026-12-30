"""Choose one value per sample and element, and record why."""

import numpy as np
import pandas as pd

from open_geochem_ml.qaqc import MAX_RELATIVE_DIFFERENCE, QAQCType
from open_geochem_ml.units import TO_PPM_FACTORS

# Two analyses of one pulp rarely agree exactly, so a value this close to a bound does not
# contradict it. This is the same relative limit used to judge pulp duplicates.
BOUND_TOLERANCE = MAX_RELATIVE_DIFFERENCE[QAQCType.PULP_DUPLICATE]

DECISION_COLUMNS = [
    "sample_id", "element", "value_ppm", "qualifier", "dl_ppm", "method_code", "batch_id",
    "raw_value", "raw_unit", "n_results", "reason",
]


def _below(value, lower):
    """True where a value is too low to be explained by noise around a '>' bound."""
    return value < lower * (1 - BOUND_TOLERANCE)


def _above(value, upper):
    """True where a value is too high to be explained by noise around a '<' bound."""
    return value > upper * (1 + BOUND_TOLERANCE)


def to_ppm(assays: pd.DataFrame) -> pd.DataFrame:
    """Add value_ppm whatever unit each assay is stored in."""
    factor = assays["unit"].map({u.value: f for u, f in TO_PPM_FACTORS.items()})
    out = assays.copy()
    out["value_ppm"] = (assays["numeric_value"] * factor).round(9)
    return out


def merge_repeats(assays: pd.DataFrame) -> pd.DataFrame:
    """
    Average uncensored results from the same method. If a method has both censored and
    uncensored results, keep the uncensored ones and say so.
    """
    keys = ["sample_id", "element", "method_code"]
    out = assays.sort_values([*keys, "batch_id", "repeat_no"], kind="stable").reset_index(drop=True)
    exact = out["qualifier"] == "="
    group = [out[k] for k in keys]
    out["n_results"] = out.groupby(keys)["value_ppm"].transform("size")
    has_exact = exact.groupby(group).transform("any")
    all_exact = exact.groupby(group).transform("all")
    out["reason"] = np.where(
        out["n_results"] == 1, "",
        np.where(
            has_exact & ~all_exact, "mean of uncensored repeats, censored repeats set aside",
            "combined " + out["n_results"].astype(str) + " repeats",
        ),
    )
    lower = out["value_ppm"].where(out["qualifier"] == ">").groupby(group).transform("max")
    upper = out["value_ppm"].where(out["qualifier"] == "<").groupby(group).transform("min")
    bad_bounds = _above(lower * (1 - BOUND_TOLERANCE), upper)
    bad_exact = exact & (_below(out["value_ppm"], lower) | _above(out["value_ppm"], upper))
    bad_exact = bad_exact.groupby(group).transform("any")
    conflict = bad_bounds | bad_exact
    out.loc[conflict, "reason"] = "CONFLICT: repeated measurements disagree with assay bounds"
    mixed = ~has_exact & lower.notna() & upper.notna() & ~conflict
    out.loc[mixed, "reason"] = "compatible upper and lower bounds; other bound retained in raw assays"

    out = out[exact | ~has_exact].copy()
    grouped = out.groupby(keys + ["qualifier"])["value_ppm"]
    # Combine only like qualifiers; never use an upper bound as a lower bound.
    combined = grouped.transform("mean").where(
        out["qualifier"] == "=",
        grouped.transform("min").where(out["qualifier"] == "<", grouped.transform("max")),
    )
    out["value_ppm"] = combined.where(out["n_results"] > 1, out["value_ppm"])
    return out.drop_duplicates(keys, keep="first")


def _pick(group: pd.DataFrame) -> tuple[int, str]:
    """Rows arrive in priority order. Return (row position, reason)."""
    first = group.iloc[0]
    q, limit = first["qualifier"], first["value_ppm"]
    if q == "=" or len(group) == 1:
        return 0, "highest-priority method" if len(group) > 1 else "only result"

    qualifiers, values = group["qualifier"].to_numpy(), group["value_ppm"].to_numpy()
    above = q == ">"
    fits = (qualifiers == "=") & (~_below(values, limit) if above else ~_above(values, limit))
    if fits.any():
        word = "over-range" if above else "below detection"
        return int(np.argmax(fits)), f"{first['method_code']} was {word}; used a method that measured it"
    same = np.flatnonzero(qualifiers == q)
    best = int(same[np.argmax(values[same])] if above else same[np.argmin(values[same])])
    if (qualifiers == "=").any():
        return best, "CONFLICT: an uncensored result contradicts the censored one; check the certificates"
    if (qualifiers != q).any():
        return best, "compatible upper and lower bounds; other bound retained in raw assays"
    return best, "every method over-range" if above else "every method below detection"


def resolve(assays: pd.DataFrame, methods: pd.DataFrame, allow_unranked: bool = False) -> pd.DataFrame:
    """
    One row per sample and element. A censored result from the preferred method gives way to
    a consistent uncensored result from another. Methods without a rank stop the run when they
    compete, because the winner would otherwise be arbitrary.
    """
    if assays.empty:
        return pd.DataFrame(columns=DECISION_COLUMNS)
    normalized = to_ppm(assays)
    keys = ["sample_id", "element"]
    # A partial digest can read "<5" on a sample that truly holds 6 ppm, so its '<' result is no
    # upper limit on the total. Set it aside when a near-total method measured the sample.
    near_total = normalized["method_code"].map(methods.set_index("method_code")["is_near_total"])
    informative = near_total.eq(True) & (normalized["qualifier"] != "<")
    has_total = informative.groupby([normalized[k] for k in keys]).transform("any")
    weak = near_total.eq(False) & (normalized["qualifier"] == "<") & has_total
    weak_keys = pd.MultiIndex.from_frame(normalized.loc[weak, keys].drop_duplicates())
    lower = normalized.loc[normalized["qualifier"] == ">"].groupby(keys)["value_ppm"].max()
    upper = normalized.loc[(normalized["qualifier"] == "<") & ~weak].groupby(keys)["value_ppm"].min()
    bounds = pd.concat([lower.rename("lower"), upper.rename("upper")], axis=1)
    conflicting = bounds.index[_above(bounds["lower"] * (1 - BOUND_TOLERANCE), bounds["upper"])]
    data = merge_repeats(normalized)
    repeat_conflicts = pd.MultiIndex.from_frame(data.loc[data["reason"].str.contains("CONFLICT"), keys])
    partial = data["method_code"].map(methods.set_index("method_code")["is_near_total"]).eq(False)
    set_aside = partial & (data["qualifier"] == "<") & pd.MultiIndex.from_frame(data[keys]).isin(weak_keys)
    data = data[~set_aside].copy()
    ranks = methods.set_index("method_code")["rank_priority"]
    data["rank"] = data["method_code"].map(ranks)

    contested = data.groupby(keys)["method_code"].transform("size") > 1
    unranked = sorted(data.loc[contested & data["rank"].isna(), "method_code"].unique())
    tied = data[contested & data["rank"].notna()].duplicated([*keys, "rank"], keep=False)
    tied_codes = sorted(data.loc[tied.index[tied], "method_code"].unique())
    if (unranked or tied_codes) and not allow_unranked:
        problem = f"no rank for {unranked}" if unranked else f"equal ranks for {tied_codes}"
        raise ValueError(
            f"Methods compete for the same sample and element but there is {problem}. "
            "Load a methods table with distinct rank_priority values."
        )

    data["rank"] = data["rank"].fillna(np.inf)
    data = data.sort_values([*keys, "rank", "method_code"], kind="stable").reset_index(drop=True)
    data["n_methods"] = data.groupby(keys)["method_code"].transform("size")
    top = data.drop_duplicates(keys, keep="first").copy()

    base = np.where(top["n_methods"] > 1, "highest-priority method", "only result")
    top["pick_reason"] = base
    # Only samples whose preferred result is censored need a closer look.
    review = top[(top["n_methods"] > 1) & (top["qualifier"] != "=")]
    if len(review):
        wanted = pd.MultiIndex.from_frame(review[keys])
        chosen = []
        subset = data[pd.MultiIndex.from_frame(data[keys]).isin(wanted)]
        for _, group in subset.groupby(keys, sort=False):
            pos, reason = _pick(group)
            row = group.iloc[[pos]].copy()
            row["pick_reason"] = reason
            chosen.append(row)
        top = pd.concat([top.drop(review.index), *chosen])

    top["reason"] = np.where(top["reason"] == "", top["pick_reason"], top["pick_reason"] + "; " + top["reason"])
    # A conflicting bound/repeat must remain visible even if a different method wins.
    selected_keys = pd.MultiIndex.from_frame(top[keys])
    flagged = selected_keys.isin(conflicting.union(repeat_conflicts))
    chosen_value = top["value_ppm"].to_numpy()
    violates_bound = (top["qualifier"].to_numpy() == "=") & (
        _below(chosen_value, lower.reindex(selected_keys).to_numpy())
        | _above(chosen_value, upper.reindex(selected_keys).to_numpy())
    )
    flagged = flagged | violates_bound
    top.loc[selected_keys.isin(weak_keys), "reason"] += "; '<' from a partial digest set aside"
    top.loc[flagged, "reason"] = "CONFLICT: incompatible assay bounds or repeats; " + top.loc[flagged, "reason"]
    top["dl_ppm"] = top["value_ppm"].where(top["qualifier"] != "=")
    return top.sort_values(keys)[DECISION_COLUMNS].reset_index(drop=True)


