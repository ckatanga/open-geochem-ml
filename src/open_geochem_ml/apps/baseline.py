"""
A baseline model for drill data, scored the way it would be used: on holes it has never seen.

The question is "given the holes drilled so far, which intervals of a new hole will exceed the
cutoff grade?". The model sees only position and the grades of nearby training holes. Other
elements from the same interval are refused as features, because their assays arrive in the same
certificate as the target.

The model has to beat inverse-distance weighting, which any geologist would try first.
Needs scikit-learn: python -m pip install "open-geochem-ml[ml]".
"""

from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from open_geochem_ml.apps.desurvey import METRES_PER_DEGREE

NEIGHBOURS = 12
# Distances are measured twice: as they are, and with depth stretched so that neighbours come
# from the same level in several holes. Fixed in advance, not tuned on the scores.
VERTICAL_STRETCH = {"idw": 1.0, "idw_level": 5.0}
TOP_SHARE = 0.10


@dataclass
class BaselineResult:
    scores: pd.DataFrame  # one row per split and predictor
    predictions: pd.DataFrame  # out-of-fold scores for every interval
    gain: dict[str, dict[str, float]]  # model minus best IDW in average precision, by split


def local_xyz(table: pd.DataFrame) -> np.ndarray:
    """Metres east, north and up from the centre of the data. Good for project-sized areas."""
    lon, lat = table.geometry.x.to_numpy(), table.geometry.y.to_numpy()
    east = (lon - lon.mean()) * METRES_PER_DEGREE * np.cos(np.radians(lat.mean()))
    north = (lat - lat.mean()) * METRES_PER_DEGREE
    return np.column_stack([east, north, table["mid_elev_m"].to_numpy(dtype=float)])


def _idw(train_xyz, train_y, xyz) -> np.ndarray:
    """Columns: weighted grade and distance to the nearest sample, for each vertical stretch."""
    from sklearn.neighbors import NearestNeighbors

    out = []
    for stretch in VERTICAL_STRETCH.values():
        scale = np.array([1.0, 1.0, stretch])
        k = min(NEIGHBOURS, len(train_xyz))
        dist, idx = NearestNeighbors(n_neighbors=k).fit(train_xyz * scale).kneighbors(xyz * scale)
        weight = 1.0 / np.maximum(dist, 1.0) ** 2
        out += [(weight * train_y[idx]).sum(axis=1) / weight.sum(axis=1), dist[:, 0]]
    return np.column_stack(out)


def _group_folds(groups: np.ndarray, folds: int, rng: np.random.Generator) -> list[tuple[np.ndarray, np.ndarray]]:
    """Deal groups at random into folds. Each group is held out once, whole."""
    names, member = np.unique(groups, return_inverse=True)
    fold = (rng.permutation(len(names)) % folds)[member]
    return [(np.flatnonzero(fold != k), np.flatnonzero(fold == k)) for k in range(folds)]


def _fold_scores(xyz, grade, ore, groups, train, test, folds, rng, seed) -> dict[str, np.ndarray]:
    from sklearn.ensemble import HistGradientBoostingClassifier

    log_grade = np.log1p(grade)
    # Neighbour features for training rows also come from other groups, as they will at test time.
    near = np.zeros((len(train), 2 * len(VERTICAL_STRETCH)))
    for a, b in _group_folds(groups[train], folds, rng):
        near[b] = _idw(xyz[train[a]], log_grade[train[a]], xyz[train[b]])
    near_test = _idw(xyz[train], log_grade[train], xyz[test])
    model = HistGradientBoostingClassifier(
        max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=50, random_state=seed
    ).fit(np.hstack([xyz[train], near]), ore[train])
    scores = {name: near_test[:, 2 * i] for i, name in enumerate(VERTICAL_STRETCH)}
    scores["model"] = model.predict_proba(np.hstack([xyz[test], near_test]))[:, 1]
    return scores


def capture(ore: np.ndarray, score: np.ndarray, share: float = TOP_SHARE) -> float:
    """Share of all ore intervals found in the top-scored 'share' of intervals."""
    top = np.argsort(-score, kind="stable")[: max(1, int(round(share * len(score))))]
    return float(ore[top].sum() / ore.sum())


def _block_groups(table: pd.DataFrame, xyz: np.ndarray, block_m: float) -> np.ndarray:
    """Square blocks by mean hole position, so a hole is never divided between blocks."""
    centre = pd.DataFrame(xyz[:, :2]).groupby(table["cv_group"].to_numpy()).transform("mean")
    cell = np.floor(centre / block_m).astype(int)
    return (cell[0].astype(str) + "_" + cell[1].astype(str)).to_numpy()


def evaluate_baseline(
    table: pd.DataFrame, target: str, cutoff_ppm: float, folds: int = 5, block_m: float = 500.0,
    n_boot: int = 200, seed: int = 0, repeats: int = 5, target_method: Optional[str] = None,
) -> BaselineResult:
    """
    Cross-validate under three splits of the same rows.

    - 'random': intervals at random. Shown only to expose leakage; never quote it.
    - 'hole': whole holes held out. The infill drilling case.
    - 'block': whole blocks of block_m metres held out. The step-out case.

    Intervals whose target is censored count as ore only if their bound settles the question;
    the rest are dropped. Scores are averaged over several random assignments of groups to folds,
    because one assignment can flatter a model. Confidence limits resample holes, because
    intervals in a hole are not independent. Results do not depend on the order of the rows.
    """
    from sklearn.metrics import average_precision_score, roc_auc_score

    # Filter before constructing labels, folds or neighbours. Legacy files have no method field.
    method_col = f"{target}_method"
    if target_method is not None:
        if method_col not in table:
            raise ValueError(f"Cannot select a method without {method_col}. Re-export the features.")
        table = table[table[method_col].eq(target_method)]
        if table[target].dropna().empty:
            raise ValueError(f"No {target} results for method {target_method}.")
    if method_col in table:
        methods = table.loc[table[target].notna(), method_col]
        if methods.isna().any() or methods.eq("").any():
            raise ValueError(f"Missing analytical method for a reported {target} value.")
        if methods.nunique() > 1:
            choices = ", ".join(sorted(methods.unique()))
            raise ValueError(f"{target} mixes analytical methods ({choices}). Select one with --target-method.")
        if len(methods):
            target_method = methods.iloc[0]
    qual = table.get(f"{target}_qual", pd.Series("=", index=table.index))
    value = table[target]
    unclear = ((qual == ">") & (value < cutoff_ppm)) | ((qual == "<") & (value > cutoff_ppm))
    usable = value.notna() & ~unclear & table["mid_elev_m"].notna() & table.geometry.notna()
    data = table[usable].sort_values("sample_id").reset_index(drop=True)
    grade = data[target].to_numpy(dtype=float)
    ore = grade >= cutoff_ppm
    holes = data["cv_group"].to_numpy()
    if pd.unique(holes).size < 2 * folds:
        raise ValueError(f"Need at least {2 * folds} holes with usable assays, found {pd.unique(holes).size}.")
    if not 0 < ore.sum() < len(ore):
        raise ValueError("The cutoff puts every interval on one side. Choose another cutoff.")

    xyz = local_xyz(data)
    blocks = _block_groups(data, xyz, block_m)
    if pd.unique(blocks).size < 2 * folds:
        raise ValueError("Too few blocks for the block split. Use a smaller block size.")
    rows = np.arange(len(data))
    rng = np.random.default_rng(seed)
    hole_rows = [np.flatnonzero(holes == h) for h in pd.unique(holes)]
    splits = {
        "random": rows,
        "hole": holes,
        "block": blocks,
    }
    samples = [
        np.concatenate([hole_rows[i] for i in rng.integers(0, len(hole_rows), len(hole_rows))]) for _ in range(n_boot)
    ]
    samples = [s for s in samples if 0 < ore[s].sum() < len(s)]
    summary, gain = [], {}
    predictions = data[["sample_id", "cv_group", target]].assign(ore=ore)
    for split, groups in splits.items():
        runs = []
        for _ in range(repeats):
            found: dict[str, np.ndarray] = {}
            for train, test in _group_folds(groups, folds, rng):
                for name, s in _fold_scores(xyz, grade, ore, groups, train, test, folds, rng, seed).items():
                    found.setdefault(name, np.zeros(len(data)))[test] = s
            runs.append(found)
        ap = {}
        for name in runs[0]:
            each = [average_precision_score(ore, r[name]) for r in runs]
            ap[name] = float(np.mean(each))
            predictions[f"{split}_{name}"] = np.mean([r[name] for r in runs], axis=0)
            summary.append({
                "split": split, "predictor": name, "average_precision": ap[name],
                "lowest": min(each), "highest": max(each),
                "roc_auc": float(np.mean([roc_auc_score(ore, r[name]) for r in runs])),
                "capture_top_10pct": float(np.mean([capture(ore, r[name]) for r in runs])),
            })
        rival = max(VERTICAL_STRETCH, key=ap.get)
        # Each resample is scored on one of the repeats in turn, so both sources of doubt count.
        diffs = [
            average_precision_score(ore[s], runs[i % repeats]["model"][s])
            - average_precision_score(ore[s], runs[i % repeats][rival][s])
            for i, s in enumerate(samples)
        ]
        low, high = np.percentile(diffs, [2.5, 97.5])
        gain[split] = {"rival": rival, "gain": ap["model"] - ap[rival], "low": float(low), "high": float(high)}
    table_out = pd.DataFrame(summary)
    table_out.attrs.update(
        target_method=target_method,
        n_intervals=len(data), n_holes=len(hole_rows), n_blocks=int(pd.unique(blocks).size), ore_share=float(ore.mean())
    )
    return BaselineResult(table_out, predictions, gain)
