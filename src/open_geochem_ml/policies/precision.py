"""
Grade-dependent precision of duplicate pairs.

A pass or fail on each pair says little about precision, because precision changes with grade:
pairs near the detection limit always look poor in relative terms. Two views are given here,
both on uncensored pairs only.

- HARD by grade bin. HARD is the half absolute relative difference, |a - b| / (a + b). Each bin
  passes when at least 90% of its pairs fall within the limit.
- Thompson and Howarth (1978). Pairs are sorted by mean grade and taken in groups. In each group
  the median absolute difference estimates the standard deviation, and a straight line through
  the groups gives sd = s0 + k * grade. s0 is the noise at zero grade, and k is the relative
  precision reached at high grade.
"""

import numpy as np
import pandas as pd

from open_geochem_ml.core.samples import SampleType
from open_geochem_ml.policies.qaqc import (
    MAX_RELATIVE_DIFFERENCE,
    MIN_DUPLICATE_PAIRS,
    REQUIRED_SHARE,
    QAQCType,
)

DUPLICATE_KIND = {
    SampleType.DUPLICATE.value: QAQCType.FIELD_DUPLICATE.value,
    SampleType.PULP_DUPLICATE.value: QAQCType.PULP_DUPLICATE.value,
}
# HARD is half the relative difference used for single pairs, so these match those defaults.
HARD_LIMITS = {kind.value: limit / 2 for kind, limit in MAX_RELATIVE_DIFFERENCE.items()}
MIN_PAIRS_PER_BIN = MIN_DUPLICATE_PAIRS
TH_GROUP_SIZE = 11
TH_MIN_PAIRS = 50
# For normal errors, median |a - b| = 0.6745 * sqrt(2) * sd, so sd = 1.0483 * median |a - b|.
MEDIAN_ABS_DIFF_TO_SD = 1 / (0.6745 * np.sqrt(2))

PAIR_COLUMNS = [
    "qaqc_type", "element", "method_code", "batch_id", "sample_id", "parent_sample_id",
    "original_ppm", "duplicate_ppm", "mean_ppm", "abs_diff_ppm", "hard",
]
GROUP_KEYS = ["element", "method_code", "qaqc_type"]


def duplicate_pairs(assays: pd.DataFrame, samples: pd.DataFrame) -> pd.DataFrame:
    """
    Match each duplicate with the first result of its parent, by element and method.
    Assays need value_ppm. Pairs where either result is censored are left out.
    """
    info = samples.set_index("sample_id")
    dups = info[info["sample_type"].isin(DUPLICATE_KIND)]
    if dups.empty or assays.empty:
        return pd.DataFrame(columns=PAIR_COLUMNS)
    exact = assays[(assays["qualifier"] == "=") & (assays["repeat_no"] == 1)]
    keys = ["sample_id", "element", "method_code"]
    exact = exact.drop_duplicates(keys)

    dup = exact[exact["sample_id"].isin(dups.index)].copy()
    dup["parent_sample_id"] = dup["sample_id"].map(dups["parent_sample_id"])
    dup["qaqc_type"] = dup["sample_id"].map(dups["sample_type"]).map(DUPLICATE_KIND)
    parent = exact[keys + ["value_ppm"]].rename(
        columns={"sample_id": "parent_sample_id", "value_ppm": "original_ppm"}
    )
    pairs = dup.merge(parent, on=["parent_sample_id", "element", "method_code"], how="inner")
    pairs = pairs.rename(columns={"value_ppm": "duplicate_ppm"})
    total = pairs["original_ppm"] + pairs["duplicate_ppm"]
    pairs["mean_ppm"] = total / 2
    pairs["abs_diff_ppm"] = (pairs["original_ppm"] - pairs["duplicate_ppm"]).abs()
    pairs["hard"] = (pairs["abs_diff_ppm"] / total).where(total > 0, 0.0)
    return pairs[PAIR_COLUMNS].sort_values([*GROUP_KEYS, "mean_ppm"]).reset_index(drop=True)


def hard_by_grade(
    pairs: pd.DataFrame,
    edges: list[float] | None = None,
    n_bins: int = 4,
    limits: dict[str, float] | None = None,
    required_share: float = REQUIRED_SHARE,
    min_pairs: int = MIN_PAIRS_PER_BIN,
) -> pd.DataFrame:
    """
    Summarise HARD in grade bins for each element, method and duplicate type.

    Give edges in ppm for fixed bins, or let each group be split into n_bins of about equal
    size. A bin with fewer than min_pairs pairs is not judged (pass_flag None).
    """
    limits = {**HARD_LIMITS, **(limits or {})}
    rows = []
    for (element, method, kind), group in pairs.groupby(GROUP_KEYS, sort=True):
        if edges is not None:
            bins = pd.cut(group["mean_ppm"], [-np.inf, *edges, np.inf])
        else:
            bins = pd.qcut(group["mean_ppm"], q=min(n_bins, len(group)), duplicates="drop")
        limit = limits[kind]
        for interval, part in group.groupby(bins, observed=True, sort=True):
            share = float((part["hard"] <= limit).mean())
            judged = len(part) >= min_pairs
            rows.append({
                "element": element, "method_code": method, "qaqc_type": kind,
                "grade_bin": str(interval), "n_pairs": len(part),
                "min_ppm": part["mean_ppm"].min(), "max_ppm": part["mean_ppm"].max(),
                "median_hard": part["hard"].median(), "p90_hard": part["hard"].quantile(0.9),
                "hard_limit": limit, "share_within": share,
                "pass_flag": (share >= required_share) if judged else None,
            })
    return pd.DataFrame(rows)


def thompson_howarth(
    pairs: pd.DataFrame, group_size: int = TH_GROUP_SIZE, min_pairs: int = TH_MIN_PAIRS
) -> pd.DataFrame:
    """
    Fit sd = s0 + k * grade for each element, method and duplicate type.

    Pairs are sorted by mean grade and cut into consecutive groups of group_size; a final
    short group is dropped. Groups with fewer than min_pairs pairs in total are reported
    without a fit. high_grade_precision is 2 * k, the 95% relative precision that the
    duplicates approach at high grade.
    """
    rows = []
    for (element, method, kind), group in pairs.groupby(GROUP_KEYS, sort=True):
        row = {"element": element, "method_code": method, "qaqc_type": kind, "n_pairs": len(group),
               "n_groups": 0, "s0_ppm": np.nan, "k": np.nan, "high_grade_precision": np.nan,
               "note": ""}
        ordered = group.sort_values("mean_ppm")
        n_groups = len(ordered) // group_size
        if len(ordered) < min_pairs or n_groups < 2:
            row["note"] = f"too few pairs for a fit (need {max(min_pairs, 2 * group_size)})"
            rows.append(row)
            continue
        used = ordered.iloc[: n_groups * group_size]
        label = np.repeat(np.arange(n_groups), group_size)
        stats = used.groupby(label).agg(grade=("mean_ppm", "median"), mad=("abs_diff_ppm", "median"))
        sd = stats["mad"] * MEDIAN_ABS_DIFF_TO_SD
        # Residuals are weighted by 1/grade, so the few highest-grade groups do not set the line.
        k, s0 = np.polyfit(stats["grade"], sd, 1, w=1 / stats["grade"])
        row.update(n_groups=n_groups, s0_ppm=s0, k=k, high_grade_precision=2 * k)
        if s0 < 0:
            row["note"] = "negative intercept; too few low-grade pairs to estimate s0"
        rows.append(row)
    return pd.DataFrame(rows)
