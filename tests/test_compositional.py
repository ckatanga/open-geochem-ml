import numpy as np
import pandas as pd
import pytest

from open_geochem_ml.apps.compositional import centered_log_ratio, impute_censored, inverse_clr


def test_impute_censored_multiplicative_preserves_ratios() -> None:
    df = pd.DataFrame(
        {
            "Au_ppm": [0.005, 0.5],
            "Cu_ppm": [200.0, 400.0],
            "Fe_ppm": [40000.0, 50000.0],
        }
    )
    cols = ["Au_ppm", "Cu_ppm", "Fe_ppm"]
    dls = {"Au_ppm": 0.005, "Cu_ppm": 1.0, "Fe_ppm": 100.0}

    orig_ratio = df.loc[0, "Cu_ppm"] / df.loc[0, "Fe_ppm"]
    imputed = impute_censored(df, cols, dls, method="multiplicative", dl_factor=0.65)

    assert np.isclose(imputed.loc[0, "Au_ppm"], 0.005 * 0.65)
    new_ratio = imputed.loc[0, "Cu_ppm"] / imputed.loc[0, "Fe_ppm"]
    assert np.isclose(orig_ratio, new_ratio)


def test_clr_zero_sum_and_inverse_roundtrip() -> None:
    df = pd.DataFrame(
        {
            "Cu_ppm": [100.0, 500.0],
            "Pb_ppm": [20.0, 50.0],
            "Zn_ppm": [80.0, 450.0],
        }
    )
    cols = ["Cu_ppm", "Pb_ppm", "Zn_ppm"]

    df_clr = centered_log_ratio(df, cols, suffix="_clr")
    clr_cols = [f"{c}_clr" for c in cols]

    row_sums = df_clr[clr_cols].sum(axis=1)
    assert np.allclose(row_sums, 0.0, atol=1e-12)

    recovered = inverse_clr(df_clr, clr_cols, closure_sum=1.0)
    expected = df[cols].div(df[cols].sum(axis=1), axis=0)
    assert np.allclose(recovered.to_numpy(), expected.to_numpy(), atol=1e-12)


def test_clr_raises_on_non_positive_values() -> None:
    df = pd.DataFrame({"Cu_ppm": [0.0, 100.0], "Zn_ppm": [50.0, 80.0]})
    with pytest.raises(ValueError, match="strictly positive"):
        centered_log_ratio(df, ["Cu_ppm", "Zn_ppm"])


def test_each_sample_uses_its_own_detection_limit() -> None:
    df = pd.DataFrame(
        {
            "Au_ppm": [0.05, 0.005, 0.006],
            "Au_ppm_qual": ["<", "<", "="],
            "Au_ppm_dl": [0.05, 0.005, np.nan],
            "Cu_ppm": [300.0, 300.0, 300.0],
        }
    )
    out = impute_censored(df, ["Au_ppm", "Cu_ppm"], {"Cu_ppm": 1.0}, dl_factor=0.65)
    assert np.allclose(out["Au_ppm"], [0.0325, 0.00325, 0.006])


def test_replacement_barely_moves_observed_trace_elements() -> None:
    df = pd.DataFrame({"Ag_ppm": [0.5], "Mo_ppm": [2.0]})
    out = impute_censored(df, ["Ag_ppm", "Mo_ppm"], {"Ag_ppm": 0.5, "Mo_ppm": 0.05})
    assert np.isclose(out.loc[0, "Mo_ppm"], 2.0, rtol=1e-6)


def test_zero_without_a_limit_is_refused() -> None:
    df = pd.DataFrame({"Au_ppm": [0.0], "Au_ppm_qual": ["="], "Au_ppm_dl": [np.nan], "Cu_ppm": [5.0]})
    with pytest.raises(ValueError, match="without a positive detection limit"):
        impute_censored(df, ["Au_ppm", "Cu_ppm"], {"Cu_ppm": 1.0})


def test_clr_refuses_gaps_and_drops_only_on_request() -> None:
    df = pd.DataFrame({"Cu_ppm": [300.0, 300.0], "Co_ppm": [10.0, 10.0], "Fe_ppm": [45000.0, np.nan]})
    with pytest.raises(ValueError, match="Missing values in 1 of 2 rows"):
        centered_log_ratio(df, list(df.columns))
    assert len(centered_log_ratio(df, list(df.columns), missing="drop")) == 1
    # Without the sparse element, identical rocks score identically.
    two = centered_log_ratio(df, ["Cu_ppm", "Co_ppm"])
    assert two.loc[0, "Cu_ppm_clr"] == two.loc[1, "Cu_ppm_clr"]
