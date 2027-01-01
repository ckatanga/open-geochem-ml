"""Choose one value per sample and element, and record why."""

import numpy as np
import pandas as pd

from open_geochem_ml.units import TO_PPM_FACTORS

DECISION_COLUMNS = [
    "sample_id", "element", "value_ppm", "qualifier", "dl_ppm", "method_code", "batch_id",
    "raw_value", "raw_unit", "n_results", "qaqc", "reason",
]
# Repeats more than this factor apart across a range limit are a contradiction, not noise.
STRADDLE_FACTOR = 2.0


def to_ppm(assays: pd.DataFrame) -> pd.DataFrame:
    """Add value_ppm whatever unit each assay is stored in."""
    factor = assays["unit"].map({u.value: f for u, f in TO_PPM_FACTORS.items()})
    out = assays.copy()
    out["value_ppm"] = (assays["numeric_value"] * factor).round(9)
    return out


def apply_qaqc(
    assays: pd.DataFrame, methods: pd.DataFrame, failed_qaqc: str = "warn"
) -> tuple[pd.DataFrame, dict[str, int]]:
    """
    Deal with results from failed batches before any value is chosen. Assays need a 'qaqc'
    column holding 'passed', 'failed' or 'not_checked'.

    1. A failed result is dropped when the same method has another result for that sample and
       element from a batch that did not fail. A re-assay replaces a failure; they are never averaged.
    2. With failed_qaqc='exclude' the remaining failed results are dropped too. Results from
       lower-ranked methods are then withheld for those samples. Laboratories order follow-up
       assays for selected grades, usually the highest, so keeping only the follow-ups would
       leave a batch represented by its richest samples.

    Returns the usable assays and a count of what was removed for each reason.
    """
    counts = {"replaced": 0, "excluded": 0, "withheld": 0}
    failed = assays["qaqc"] == "failed"
    if not failed.any():
        return assays, counts
    same_method = [assays[k] for k in ("sample_id", "element", "method_code")]
    replaced = failed & (~failed).groupby(same_method).transform("any")
    counts["replaced"] = int(replaced.sum())
    out, failed = assays[~replaced], failed[~replaced]
    if failed_qaqc != "exclude" or not failed.any():
        return out, counts

    rank = out["method_code"].map(methods.set_index("method_code")["rank_priority"]).astype(float)
    best_failed = rank.fillna(-np.inf).where(failed).groupby([out["sample_id"], out["element"]]).transform("min")
    # NaN means no failure for that sample and element. An unranked method never outranks one.
    withheld = ~failed & best_failed.notna() & ~(rank < best_failed)
    counts["excluded"], counts["withheld"] = int(failed.sum()), int(withheld.sum())
    return out[~failed & ~withheld], counts


def _joined(values: pd.Series) -> str:
    return "+".join(dict.fromkeys(values))


def _worst(values: pd.Series) -> str:
    return next(s for s in ("failed", "not_checked", "passed") if (values == s).any())


def merge_repeats(assays: pd.DataFrame) -> pd.DataFrame:
    """
    Combine results from the same method into one.

    - All uncensored: the mean.
    - Uncensored and '<': the mean of the uncensored results, with a note.
    - Uncensored and '>': the true mean is at least the mean with each '>' counted at its limit,
      so the result is that lower bound, still marked '>'. A method that measured the grade can
      then take over. Averaging only the uncensored repeats would hide the over-range evidence.
    - Results on both sides of the range, or far apart across a limit, are marked CONFLICT.
    """
    keys = ["sample_id", "element", "method_code"]
    out = assays.sort_values([*keys, "batch_id", "repeat_no"], kind="stable").reset_index(drop=True)
    if "qaqc" not in out:
        out["qaqc"] = "not_checked"
    sizes = out.groupby(keys)["value_ppm"].transform("size")
    out["n_results"], out["reason"] = sizes, ""
    single = out[sizes == 1]
    merged = []
    for _, g in out[sizes > 1].groupby(keys, sort=False):
        row = g.iloc[[0]].copy()
        q, v = g["qualifier"], g["value_ppm"]
        exact, low, high = v[q == "="], v[q == "<"], v[q == ">"]
        kind, value, reason = "=", exact.mean(), f"combined {len(g)} repeats"
        if len(high) and len(low):
            kind, value = ">", high.max()
            reason = "CONFLICT: repeats are both above and below range"
        elif len(high) and len(exact):
            kind, value = ">", v.mean()
            reason = "repeats straddle the upper limit, kept as a lower bound"
            if exact.min() * STRADDLE_FACTOR < high.max():
                reason = "CONFLICT: a repeat is far below an over-range repeat"
        elif len(low) and len(exact):
            reason = "mean of uncensored repeats, censored repeats set aside"
            if exact.max() > STRADDLE_FACTOR * low.max():
                reason = "CONFLICT: a repeat is far above a below-detection repeat"
        elif len(high):
            kind, value = ">", high.max()
        elif len(low):
            kind, value = "<", low.min()
        row["qualifier"], row["value_ppm"], row["reason"] = kind, value, reason
        row["batch_id"], row["qaqc"] = _joined(g["batch_id"]), _worst(g["qaqc"])
        row["raw_value"], row["raw_unit"] = "; ".join(g["raw_value"]), _joined(g["raw_unit"])
        merged.append(row)
    return pd.concat([single, *merged]).reset_index(drop=True) if merged else single.reset_index(drop=True)


def _pick(group: pd.DataFrame) -> tuple[int, str]:
    """Rows arrive in priority order. Return (row position, reason)."""
    first = group.iloc[0]
    q, limit = first["qualifier"], first["value_ppm"]
    if q == "=" or len(group) == 1:
        return 0, "highest-priority method" if len(group) > 1 else "only result"

    qualifiers, values = group["qualifier"].to_numpy(), group["value_ppm"].to_numpy()
    above = q == ">"
    fits = (qualifiers == "=") & ((values >= limit) if above else (values <= limit))
    if fits.any():
        word = "over-range" if above else "below detection"
        return int(np.argmax(fits)), f"{first['method_code']} was {word}; used a method that measured it"
    same = np.flatnonzero(qualifiers == q)
    best = int(same[np.argmax(values[same])] if above else same[np.argmin(values[same])])
    if (qualifiers == "=").any():
        return best, "CONFLICT: an uncensored result contradicts the censored one; check the certificates"
    return best, "every method over-range" if above else "every method below detection"


def resolve(assays: pd.DataFrame, methods: pd.DataFrame, allow_unranked: bool = False) -> pd.DataFrame:
    """
    One row per sample and element. A censored result from the preferred method gives way to
    a consistent uncensored result from another. Methods without a rank stop the run when they
    compete, because the winner would otherwise be arbitrary.
    """
    if assays.empty:
        return pd.DataFrame(columns=DECISION_COLUMNS)
    data = merge_repeats(to_ppm(assays))
    ranks = methods.set_index("method_code")["rank_priority"]
    data["rank"] = data["method_code"].map(ranks)

    keys = ["sample_id", "element"]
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
    top["dl_ppm"] = top["value_ppm"].where(top["qualifier"] != "=")
    return top.sort_values(keys)[DECISION_COLUMNS].reset_index(drop=True)


