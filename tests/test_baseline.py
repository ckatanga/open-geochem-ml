import geopandas as gpd
import numpy as np
import pytest

from open_geochem_ml.apps.baseline import _group_folds, capture, evaluate_baseline


def holes(signal: bool, n: int = 60, depth: int = 20, seed: int = 1) -> gpd.GeoDataFrame:
    """Vertical holes. With signal, grade depends on position; otherwise only on the hole."""
    rng = np.random.default_rng(seed)
    x, y = rng.uniform(0, 2000, n), rng.uniform(0, 2000, n)
    hole = np.repeat(np.arange(n), depth)
    z = np.tile(np.arange(depth) * -10.0, n)
    drift = np.sin(x / 300)[hole] + np.cos(y / 300)[hole] + np.sin(z / 40) if signal else rng.normal(0, 1, n)[hole]
    grade = np.exp(drift + rng.normal(0, 0.2, len(hole))) * 1000
    return gpd.GeoDataFrame(
        {"sample_id": [f"S{i}" for i in range(len(hole))], "cv_group": [f"H{h}" for h in hole], "mid_elev_m": z, "Cu_ppm": grade, "Cu_ppm_qual": "="},
        geometry=gpd.points_from_xy(27 + x[hole] / 111_320, y[hole] / 111_320), crs="EPSG:4326",
    )


def ap(res, split: str, who: str = "model") -> float:
    s = res.scores
    return float(s[(s["split"] == split) & (s["predictor"] == who)]["average_precision"].iloc[0])


def test_hole_split_removes_leakage_that_a_random_split_rewards() -> None:
    """Grades here are constant within a hole and random between holes: nothing can be predicted."""
    res = evaluate_baseline(holes(signal=False), "Cu_ppm", 1000, n_boot=20, repeats=2)
    base = res.scores.attrs["ore_share"]
    assert ap(res, "random") > base + 0.3
    assert abs(ap(res, "hole") - base) < 0.15


def test_model_learns_a_real_spatial_signal() -> None:
    res = evaluate_baseline(holes(signal=True), "Cu_ppm", 1000, n_boot=20, repeats=2)
    assert ap(res, "hole") > res.scores.attrs["ore_share"] + 0.2


def test_over_range_values_count_only_when_they_settle_the_question() -> None:
    table = holes(signal=True)
    table.loc[:9, ["Cu_ppm", "Cu_ppm_qual"]] = [500.0, ">"]  # could be ore or waste
    table.loc[10:19, ["Cu_ppm", "Cu_ppm_qual"]] = [5000.0, ">"]  # ore either way
    res = evaluate_baseline(table, "Cu_ppm", 1000, n_boot=5, repeats=1)
    assert len(res.predictions) == len(table) - 10


def test_too_few_holes_is_refused() -> None:
    with pytest.raises(ValueError, match="holes"):
        evaluate_baseline(holes(signal=True, n=6), "Cu_ppm", 1000)


def test_capture() -> None:
    assert capture(np.array([1, 0, 0, 0, 0, 0, 0, 0, 0, 1]), np.arange(10, 0, -1)) == 0.5


def test_scores_do_not_depend_on_row_order() -> None:
    table = holes(signal=True)
    a = evaluate_baseline(table, "Cu_ppm", 1000, n_boot=5, repeats=1)
    b = evaluate_baseline(table.sample(frac=1, random_state=3), "Cu_ppm", 1000, n_boot=5, repeats=1)
    assert a.scores.equals(b.scores) and a.gain == b.gain


def test_groups_are_never_divided_between_folds() -> None:
    groups = np.repeat(np.arange(23), 7)
    parts = _group_folds(groups, 5, np.random.default_rng(0))
    assert sorted(np.concatenate([test for _, test in parts])) == list(range(len(groups)))
    assert all(not set(groups[a]) & set(groups[b]) for a, b in parts)


def test_mixed_methods_must_be_separated_before_model_fitting() -> None:
    table = holes(signal=True)
    table["Cu_ppm_method"] = np.where(np.arange(len(table)) % 2, "LAB", "XRF")
    with pytest.raises(ValueError, match="mixes analytical methods"):
        evaluate_baseline(table, "Cu_ppm", 1000)
    with pytest.raises(ValueError, match="No Cu_ppm results"):
        evaluate_baseline(table, "Cu_ppm", 1000, target_method="OTHER")
    result = evaluate_baseline(table, "Cu_ppm", 1000, n_boot=5, repeats=1, target_method="LAB")
    assert result.scores.attrs["target_method"] == "LAB"
    assert set(result.predictions.sample_id) == set(table.loc[table.Cu_ppm_method == "LAB", "sample_id"])
