"""Tests for FastF1's curvature-from-X/Y derivation.

We don't need FastF1 installed to test the math — feed synthetic X/Y
polylines and check kappa.
"""

import math
import numpy as np
import pytest

from fastf1_loader import curvature_from_xy


def test_straight_line_has_zero_curvature():
    x = np.linspace(0, 1000, 501)
    y = np.zeros_like(x)
    s, kappa = curvature_from_xy(x, y)
    # ignore boundary samples (filter edge effects)
    interior = kappa[10:-10]
    assert np.allclose(interior, 0.0, atol=1e-6)


def test_unit_circle_kappa_equals_inverse_radius():
    R = 80.0
    theta = np.linspace(0, 2 * math.pi, 4000)
    x = R * np.cos(theta)
    y = R * np.sin(theta)
    s, kappa = curvature_from_xy(x, y)

    interior = kappa[100:-100]
    expected = 1.0 / R
    assert interior.mean() == pytest.approx(expected, rel=0.05)


def test_distance_is_monotone():
    theta = np.linspace(0, math.pi, 500)
    x = 100.0 * np.cos(theta)
    y = 100.0 * np.sin(theta)
    s, _ = curvature_from_xy(x, y)
    assert np.all(np.diff(s) >= 0)
