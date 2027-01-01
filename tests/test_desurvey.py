import numpy as np
import pytest

from open_geochem_ml.apps.desurvey import hole_offsets


def test_straight_hole() -> None:
    got = hole_offsets(np.array([0.0]), np.array([0.0]), np.array([-60.0]), np.array([0.0, 100.0]))
    assert got == pytest.approx(np.array([[0, 0, 0], [0, 50, -86.6025404]]), abs=1e-6)


def test_quarter_circle_matches_geometry() -> None:
    """Vertical at the collar and horizontal to the east at the end is an exact circular arc."""
    length = 100.0
    radius = length / (np.pi / 2)
    at = np.array([0.0, 50.0, 100.0])
    got = hole_offsets(np.array([0.0, length]), np.array([90.0, 90.0]), np.array([-90.0, 0.0]), at)
    angle = at / radius
    expected = np.column_stack([radius * (1 - np.cos(angle)), np.zeros(3), -radius * np.sin(angle)])
    assert got == pytest.approx(expected, abs=1e-6)


def test_deep_first_reading_and_unsorted_input() -> None:
    a = hole_offsets(np.array([50.0, 20.0]), np.array([0.0, 0.0]), np.array([-80.0, -90.0]), np.array([10.0, 30.0, 70.0]))
    assert a[0] == pytest.approx([0, 0, -10])
    assert (np.diff(a[:, 2]) < 0).all()


def test_repeated_depth_is_refused() -> None:
    with pytest.raises(ValueError, match="same depth"):
        hole_offsets(np.array([0.0, 0.0]), np.zeros(2), np.full(2, -90.0), np.array([5.0]))
