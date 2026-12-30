from typing import Literal, Optional

import numpy as np
import pandas as pd


def impute_censored(
    df: pd.DataFrame,
    element_cols: list[str],
    detection_limits: Optional[dict[str, float]] = None,
    method: Literal["multiplicative", "simple"] = "multiplicative",
    dl_factor: float = 0.65,
    total: float = 1e6,
) -> pd.DataFrame:
    """
    Replace below-detection values so all entries are strictly positive.

    Censored cells come from the '<col>_qual' and '<col>_dl' columns that the exporter writes,
    so each sample uses its own detection limit. detection_limits is a fallback for columns
    without them. 'total' is the full composition in the data's units (1e6 for ppm). Observed
    values shrink by the added mass divided by that total, which keeps their ratios.
    """
    if not (0.0 < dl_factor < 1.0):
        raise ValueError(f"'dl_factor' must be between 0 and 1, got {dl_factor}.")
    if method not in ("multiplicative", "simple"):
        raise ValueError(f"Unknown imputation method: '{method}'")

    X = df[element_cols].to_numpy(dtype=float, copy=True)
    censored = np.zeros(X.shape, dtype=bool)
    limits = np.full(X.shape, np.nan)
    fallback = detection_limits or {}
    for j, col in enumerate(element_cols):
        if f"{col}_qual" in df and f"{col}_dl" in df:
            censored[:, j] = (df[f"{col}_qual"] == "<").to_numpy(dtype=bool)
            limits[:, j] = df[f"{col}_dl"].to_numpy(dtype=float)
            zero = X[:, j] <= 0.0
            censored[:, j] |= zero
            limits[zero & ~(limits[:, j] > 0), j] = fallback.get(col, np.nan)
        else:
            if col not in fallback:
                raise ValueError(f"Missing detection limits for columns: ['{col}']")
            limits[:, j] = fallback[col]
            censored[:, j] = X[:, j] <= fallback[col]
    if (censored & ~(limits > 0)).any():
        bad = [c for c, b in zip(element_cols, (censored & ~(limits > 0)).any(axis=0)) if b]
        raise ValueError(f"Censored values without a positive detection limit in {bad}.")

    replacement = np.where(censored, limits * dl_factor, 0.0)
    if method == "multiplicative":
        added = replacement.sum(axis=1, keepdims=True)
        if (added >= total).any():
            raise ValueError("Replacement values exceed the composition total. Check units and 'total'.")
        X = X * (1.0 - added / total)
    out = df.copy()
    out[element_cols] = np.where(censored, replacement, X)
    return out


def centered_log_ratio(
    df: pd.DataFrame,
    element_cols: list[str],
    suffix: str = "_clr",
    drop_original: bool = False,
    missing: Literal["error", "drop"] = "error",
) -> pd.DataFrame:
    """
    Apply the Centered Log-Ratio (CLR) transformation across compositional columns:

        clr(x)_i = ln(x_i) - (1 / D) * sum(ln(x_j))

    Every row must use the same parts. A row with a gap has a different geometric mean, so its
    scores cannot be compared with the rest. Such rows stop the run, or are dropped on request.
    """
    if missing not in ("error", "drop"):
        raise ValueError("missing must be 'error' or 'drop'.")
    if len(element_cols) < 2:
        raise ValueError("CLR needs at least two columns.")
    gaps = df[element_cols].isna()
    if gaps.to_numpy().any():
        if missing == "error":
            counts = {c: int(n) for c, n in gaps.sum().items() if n}
            raise ValueError(
                f"Missing values in {int(gaps.any(axis=1).sum())} of {len(df)} rows: {counts}. "
                "Drop sparse elements or drop incomplete rows."
            )
        df = df[~gaps.any(axis=1)]
    out = df.copy()
    X = out[element_cols].to_numpy(dtype=float)
    if (X <= 0.0).any():
        raise ValueError(
            "CLR requires strictly positive values. Run impute_censored() before centered_log_ratio()."
        )

    log_x = np.log(X)
    out[[f"{col}{suffix}" for col in element_cols]] = log_x - log_x.mean(axis=1, keepdims=True)
    return out.drop(columns=element_cols) if drop_original else out


def inverse_clr(
    df: pd.DataFrame,
    clr_cols: list[str],
    closure_sum: float = 1.0,
) -> pd.DataFrame:
    """
    Map CLR-transformed values (e.g., cluster centroids) back to the simplex
    with a specified closure sum (1.0 for proportions, 100.0 for wt%, 1e6 for ppm).
    """
    Z = df[clr_cols].to_numpy(dtype=float)
    exp_z = np.exp(Z - np.nanmax(Z, axis=1, keepdims=True))
    closed = (exp_z / np.nansum(exp_z, axis=1, keepdims=True)) * closure_sum

    out_cols = [col.removesuffix("_clr") for col in clr_cols]
    return pd.DataFrame(closed, columns=out_cols, index=df.index)
