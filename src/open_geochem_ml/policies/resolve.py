"""Choose one value per sample and element, and record why."""

import numpy as np
import pandas as pd

from open_geochem_ml.core.methods import InstrumentType
from open_geochem_ml.core.units import TO_PPM_FACTORS
from open_geochem_ml.policies.policy import DEFAULT, Policy

RESULT_SEPARATOR = "; "
DECISION_COLUMNS = [
    "sample_id", "element", "value_ppm", "qualifier", "dl_ppm", "method_code", "batch_id",
    "raw_value", "raw_unit", "n_results", "qaqc", "reason", "policy", "result_ids",
]


# Two analyses of one pulp rarely agree exactly, so a value slightly past a bound is not a contradiction.
def _below(value, lower, tolerance):
    """True where a value is too low to be explained by noise around a '>' bound."""
    return value < lower * (1 - tolerance)


def _above(value, upper, tolerance):
    """True where a value is too high to be explained by noise around a '<' bound."""
    return value > upper * (1 + tolerance)


def to_ppm(assays: pd.DataFrame) -> pd.DataFrame:
    """Add value_ppm whatever unit each assay is stored in."""
    factor = assays["unit"].map({u.value: f for u, f in TO_PPM_FACTORS.items()})
    out = assays.copy()
    out["value_ppm"] = (assays["numeric_value"] * factor).round(9)
    return out


def apply_qaqc(
    assays: pd.DataFrame, methods: pd.DataFrame, rejected: pd.Series, drop: bool = True
) -> tuple[pd.DataFrame, pd.Series]:
    """
    Deal with results whose batch was rejected, before any value is chosen.

    1. A rejected result is dropped when the same method has another result for that sample and
       element from a batch that was not rejected. A re-assay replaces a failure; they are never
       averaged.
    2. With drop=True the remaining rejected results are dropped too. Results from lower-ranked
       methods are then withheld for those samples. Laboratories order follow-up assays for
       selected grades, usually the highest, so keeping only the follow-ups would leave a batch
       represented by its richest samples.

    Returns the usable assays, and the reason each of the others was set aside. Nothing is deleted.
    """
    reasons = pd.Series("", index=assays.index, dtype=object)
    if not rejected.any():
        return assays, reasons[reasons != ""]
    same_method = [assays[k] for k in ("sample_id", "element", "method_code")]
    replaced = rejected & (~rejected).groupby(same_method).transform("any")
    reasons[replaced] = "replaced_by_reassay"
    left = rejected & ~replaced
    if drop and left.any():
        rank = assays["method_code"].map(methods.set_index("method_code")["rank_priority"]).astype(float)
        keys = [assays["sample_id"], assays["element"]]
        best = rank.fillna(-np.inf).where(left).groupby(keys).transform("min")
        # NaN means nothing was rejected for that sample and element. An unranked method never outranks.
        withheld = ~rejected & best.notna() & ~(rank < best)
        reasons[left], reasons[withheld] = "batch_rejected", "follow_up_withheld"
    return assays[reasons == ""], reasons[reasons != ""]


def _joined(values: pd.Series) -> str:
    return "+".join(dict.fromkeys(values))


def _worst(values: pd.Series) -> str:
    return next(s for s in ("failed", "not_checked", "passed") if (values == s).any())


def merge_repeats(assays: pd.DataFrame, tolerance: float = DEFAULT.bound_tolerance) -> pd.DataFrame:
    """
    Combine results from the same method into one.

    - Measured repeats: the mean. A '<' or '>' that agrees with them is set aside with a note.
    - Measured values just under a '>': the true mean is at least the mean with each '>' counted
      at its limit, so the result is that lower bound, still marked '>'. A method that measured the
      grade can then take over. Averaging only the measured repeats would hide the over-range one.
    - Repeats that contradict a bound by more than the tolerance are marked CONFLICT.
    """
    keys = ["sample_id", "element", "method_code"]
    out = assays.sort_values([*keys, "batch_id", "repeat_no"], kind="stable").reset_index(drop=True)
    if "qaqc" not in out:
        out["qaqc"] = "not_checked"
    if "assay_id" not in out:
        out["assay_id"] = ""
    sizes = out.groupby(keys)["value_ppm"].transform("size")
    out["n_results"], out["reason"] = sizes, ""
    single = out[sizes == 1]
    merged = []
    for _, g in out[sizes > 1].groupby(keys, sort=False):
        row = g.iloc[[0]].copy()
        q, v = g["qualifier"], g["value_ppm"]
        exact, low, high = v[q == "="], v[q == "<"], v[q == ">"]
        kind, value, reason = "=", exact.mean(), f"combined {len(g)} repeats"
        if not len(exact):
            kind, value = (">", high.max()) if len(high) else ("<", low.min())
            if len(high) and len(low):
                reason = "compatible upper and lower bounds; other bound retained in raw assays"
        elif len(high) and not len(low) and exact.min() < high.max():
            kind, value = ">", pd.concat([exact, high]).mean()
            reason = "repeats straddle the upper limit, kept as a lower bound"
        elif len(low) or len(high):
            reason = "mean of uncensored repeats, censored repeats set aside"
        disagree = len(low) and len(high) and _above(high.max() * (1 - tolerance), low.min(), tolerance)
        disagree = disagree or (len(high) and _below(exact, high.max(), tolerance).any())
        disagree = disagree or (len(low) and _above(exact, low.min(), tolerance).any())
        if disagree:
            reason = "CONFLICT: repeated measurements disagree with assay bounds"
        row["qualifier"], row["value_ppm"], row["reason"] = kind, value, reason
        row["batch_id"], row["qaqc"] = _joined(g["batch_id"]), _worst(g["qaqc"])
        row["assay_id"] = RESULT_SEPARATOR.join(g["assay_id"])
        row["raw_value"], row["raw_unit"] = "; ".join(g["raw_value"]), _joined(g["raw_unit"])
        merged.append(row)
    return pd.concat([single, *merged]).reset_index(drop=True) if merged else single.reset_index(drop=True)


def _pick(group: pd.DataFrame, tolerance: float) -> tuple[int, str]:
    """Rows arrive in priority order. Return (row position, reason)."""
    first = group.iloc[0]
    q, limit = first["qualifier"], first["value_ppm"]
    if q == "=" or len(group) == 1:
        return 0, "highest-priority method" if len(group) > 1 else "only result"

    qualifiers, values = group["qualifier"].to_numpy(), group["value_ppm"].to_numpy()
    above = q == ">"
    fits = (qualifiers == "=") & (~_below(values, limit, tolerance) if above else ~_above(values, limit, tolerance))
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


def _set_aside_screening(assays: pd.DataFrame, methods: pd.DataFrame) -> pd.DataFrame:
    """
    A portable XRF cannot overrule a laboratory. Its noise near detection would otherwise read as a
    contradiction of a good '<' result. It is used only where no laboratory result exists.
    """
    if "instrument" not in methods:
        return assays
    screening = assays["method_code"].map(methods.set_index("method_code")["instrument"]).eq(InstrumentType.PXRF.value)
    has_lab = (~screening).groupby([assays["sample_id"], assays["element"]]).transform("any")
    return assays[~(screening & has_lab)]


def resolve(
    assays: pd.DataFrame, methods: pd.DataFrame, allow_unranked: bool = False, policy: Policy = DEFAULT
) -> pd.DataFrame:
    """
    One row per sample and element. A censored result from the preferred method gives way to
    a consistent uncensored result from another. Methods without a rank stop the run when they
    compete, because the winner would otherwise be arbitrary.
    """
    if assays.empty:
        return pd.DataFrame(columns=DECISION_COLUMNS)
    tolerance = policy.bound_tolerance
    normalized = _set_aside_screening(to_ppm(assays), methods)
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
    conflicting = bounds.index[_above(bounds["lower"] * (1 - tolerance), bounds["upper"], tolerance)]
    data = merge_repeats(normalized, tolerance)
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
            pos, reason = _pick(group, tolerance)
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
        _below(chosen_value, lower.reindex(selected_keys).to_numpy(), tolerance)
        | _above(chosen_value, upper.reindex(selected_keys).to_numpy(), tolerance)
    )
    flagged = flagged | violates_bound
    top.loc[selected_keys.isin(weak_keys), "reason"] += "; '<' from a partial digest set aside"
    top.loc[flagged, "reason"] = "CONFLICT: incompatible assay bounds or repeats; " + top.loc[flagged, "reason"]
    top["dl_ppm"] = top["value_ppm"].where(top["qualifier"] != "=")
    top["policy"], top["result_ids"] = policy.name, top["assay_id"]
    return top.sort_values(keys)[DECISION_COLUMNS].reset_index(drop=True)


