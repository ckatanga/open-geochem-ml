import numpy as np
import pandas as pd
import pytest

from open_geochem_ml.policies.checks import evaluate
from open_geochem_ml.policies.precision import duplicate_pairs, hard_by_grade, thompson_howarth
from open_geochem_ml.policies.qaqc import QAQCBatch


def simulated(n: int, s0: float, k: float, seed: int = 1, kind: str = "pulp_duplicate"):
    """Assays and samples for n duplicate pairs whose error follows sd = s0 + k * grade."""
    rng = np.random.default_rng(seed)
    grade = rng.lognormal(np.log(200), 1.2, n)
    sd = s0 + k * grade
    first, second = grade + rng.normal(0, sd), grade + rng.normal(0, sd)
    first, second = np.clip(first, 0.01, None), np.clip(second, 0.01, None)
    ids = [f"S{i}" for i in range(n)]
    samples = pd.DataFrame({
        "sample_id": ids + [f"D{i}" for i in range(n)],
        "sample_type": ["drill_core"] * n + [kind] * n,
        "parent_sample_id": [None] * n + ids,
    })
    assays = pd.DataFrame({
        "sample_id": samples["sample_id"], "element": "Cu", "method_code": "MS61",
        "batch_id": "B1", "qualifier": "=", "repeat_no": 1,
        "value_ppm": np.concatenate([first, second]),
    })
    return assays, samples


def test_pairs_match_parents_and_skip_censored() -> None:
    assays, samples = simulated(3, 1.0, 0.05)
    assays.loc[assays["sample_id"] == "D2", "qualifier"] = "<"
    pairs = duplicate_pairs(assays, samples)
    assert sorted(pairs["sample_id"]) == ["D0", "D1"]
    row = pairs.iloc[0]
    assert row["hard"] == pytest.approx(row["abs_diff_ppm"] / (2 * row["mean_ppm"]))
    assert set(pairs["qaqc_type"]) == {"pulp_duplicate"}


def test_thompson_howarth_recovers_the_error_model() -> None:
    pairs = duplicate_pairs(*simulated(2000, s0=2.0, k=0.04))
    fit = thompson_howarth(pairs).iloc[0]
    assert fit["n_groups"] == 2000 // 11
    assert fit["k"] == pytest.approx(0.04, rel=0.25)
    assert fit["s0_ppm"] == pytest.approx(2.0, abs=1.5)
    assert fit["high_grade_precision"] == pytest.approx(2 * fit["k"])


def test_thompson_howarth_needs_enough_pairs() -> None:
    fit = thompson_howarth(duplicate_pairs(*simulated(20, 1.0, 0.05))).iloc[0]
    assert np.isnan(fit["k"]) and "too few" in fit["note"]


def test_hard_by_grade_shows_poor_precision_near_detection() -> None:
    # A fixed 3 ppm of noise ruins low-grade pairs and hardly matters at high grade.
    pairs = duplicate_pairs(*simulated(400, s0=3.0, k=0.01))
    table = hard_by_grade(pairs, edges=[50, 500])
    low, high = table.iloc[0], table.iloc[-1]
    assert low["n_pairs"] >= 10 and high["n_pairs"] >= 10
    assert low["median_hard"] > high["median_hard"]
    assert (low["pass_flag"], high["pass_flag"]) == (False, True)


def test_small_bins_are_not_judged() -> None:
    table = hard_by_grade(duplicate_pairs(*simulated(6, 1.0, 0.02)), n_bins=2)
    assert table["pass_flag"].isna().all()
    assert table["n_pairs"].sum() == 6


def test_crm_warning_band() -> None:
    base = dict(batch_id="B1", lab_job_id="J", element="Cu", qaqc_type="crm", crm_id="C1",
                expected_val=1000.0, expected_sd=20.0)
    inside, warned, failed = (QAQCBatch(**base, measured_val=v) for v in (1030.0, 1050.0, 1070.0))
    assert (inside.pass_flag, inside.warn_flag) == (True, False)
    assert (warned.pass_flag, warned.warn_flag) == (True, True)
    assert (failed.pass_flag, failed.warn_flag) == (False, False)


@pytest.mark.parametrize(
    ("original", "duplicate", "dl", "expected"),
    [
        (2.0, 4.0, 1.0, True),       # 67% apart, but within two detection limits
        (2.0, 4.0, None, False),     # no detection limit known: flat 10% rule
        (1000.0, 1080.0, 1.0, True), # 7.7% apart at high grade
        (1000.0, 1150.0, 1.0, False),
        (0.0, 15.0, 1.0, False),     # a gross miss near detection still fails
    ],
)
def test_duplicate_limit_loosens_near_detection(original, duplicate, dl, expected) -> None:
    result = QAQCBatch(batch_id="B", lab_job_id="J", element="Cu", qaqc_type="pulp_duplicate",
                       expected_val=original, measured_val=duplicate, lower_dl=dl)
    assert result.pass_flag is expected


def test_evaluate_passes_the_detection_limit_to_duplicates() -> None:
    samples = pd.DataFrame({
        "sample_id": ["S1", "D1", "S2"], "sample_type": ["soil", "pulp_duplicate", "soil"],
        "parent_sample_id": [None, "S1", None], "crm_id": [None, None, None],
    })
    assays = pd.DataFrame({
        "sample_id": ["S1", "D1", "S2"], "element": "Cu", "method_code": "MS61",
        "batch_id": "B1", "repeat_no": 1, "qualifier": ["=", "=", "<"],
        "value_ppm": [2.0, 4.0, 1.0],
    })
    empty = pd.DataFrame(columns=["crm_id", "element", "method_code", "certified_ppm", "sd_ppm"])
    blanks = pd.DataFrame(columns=["element", "method_code", "max_ppm"])
    (result,) = evaluate(assays, samples, empty, blanks)
    assert (result.lower_dl, result.pass_flag) == (1.0, True)
