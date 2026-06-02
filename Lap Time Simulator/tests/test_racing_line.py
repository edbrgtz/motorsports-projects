"""Tests for the racing-line module (Milestone 7)."""

import math
import numpy as np
import pytest

from racing_line import (
    Line, offset_line, offsets_from_control_points, _curvature_from_xy,
)


def _circle_xy(R: float, n: int = 1000):
    theta = np.linspace(0, 2 * math.pi, n)
    return R * np.cos(theta), R * np.sin(theta)


# ---------- Line construction ----------

def test_line_from_xy_recovers_distance():
    R = 80.0
    x, y = _circle_xy(R)
    line = Line.from_xy(x, y)
    expected_length = 2 * math.pi * R
    assert line.length == pytest.approx(expected_length, rel=0.01)


def test_line_curvature_matches_inverse_radius():
    R = 80.0
    x, y = _circle_xy(R)
    line = Line.from_xy(x, y)
    interior = line.curvature[100:-100]
    # smoothed magnitude should hit 1/R within 5%
    assert np.mean(np.abs(interior)) == pytest.approx(1.0 / R, rel=0.05)


# ---------- offset_line ----------

def test_zero_offset_is_identity():
    R = 50.0
    x, y = _circle_xy(R)
    ref = Line.from_xy(x, y)
    new = offset_line(ref, np.zeros_like(ref.distance))
    # X/Y should be (almost) identical — tiny float drift from re-derivation
    assert np.allclose(new.x, ref.x, atol=1e-6)
    assert np.allclose(new.y, ref.y, atol=1e-6)


def test_constant_inward_offset_shrinks_circle():
    R = 100.0
    offset_in = 10.0  # toward center for a CCW circle, left-normal = inward
    x, y = _circle_xy(R)
    ref = Line.from_xy(x, y)
    # For a CCW circle, the left-normal points INWARD, so positive offset
    # shrinks the circle.
    new = offset_line(ref, np.full(len(ref.distance), offset_in))
    new_R = np.mean(np.hypot(new.x, new.y))
    assert new_R == pytest.approx(R - offset_in, abs=1.0)


def test_offset_length_mismatch_raises():
    x, y = _circle_xy(50.0)
    ref = Line.from_xy(x, y)
    with pytest.raises(ValueError):
        offset_line(ref, np.array([0.0, 0.0]))


# ---------- spline control points ----------

def test_spline_offsets_closed_endpoints():
    """Control-point spline must produce equal start and end offsets."""
    length = 1000.0
    n = 500
    ctrl = np.array([2.0, 0.0, -1.0, 1.0, -2.0])  # last != first on purpose
    o = offsets_from_control_points(length, n, ctrl)
    assert o[0] == pytest.approx(o[-1], abs=1e-6)


def test_spline_interpolation_zero_when_all_zero():
    o = offsets_from_control_points(1000.0, 500, np.zeros(5))
    assert np.allclose(o, 0.0)


# ---------- curvature helper ----------

def test_curvature_from_xy_straight_line_is_zero():
    x = np.linspace(0, 500, 501)
    y = np.zeros_like(x)
    s, k = _curvature_from_xy(x, y)
    assert np.allclose(k[20:-20], 0.0, atol=1e-6)
