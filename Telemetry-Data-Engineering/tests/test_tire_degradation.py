"""Tests for analytics.tire_analysis.degradation."""

from __future__ import annotations
import pytest

from analytics.lap_analysis.lap_summary import analyze_session
from analytics.tire_analysis.degradation import (
    analyze_tire_degradation, _linfit,
)
from tests.test_lap_summary import _lap


def test_linfit_recovers_known_slope():
    xs = [1.0, 2.0, 3.0, 4.0, 5.0]
    ys = [2.0, 4.0, 6.0, 8.0, 10.0]    # y = 2x
    fit = _linfit(xs, ys)
    assert fit is not None
    assert fit.slope == pytest.approx(2.0, abs=1e-9)
    assert fit.intercept == pytest.approx(0.0, abs=1e-9)
    assert fit.r_squared == pytest.approx(1.0)


def test_linfit_returns_none_for_too_few_points():
    assert _linfit([1.0], [2.0]) is None


def test_linfit_returns_none_for_constant_x():
    # All x identical → can't fit
    assert _linfit([5.0, 5.0, 5.0], [1.0, 2.0, 3.0]) is None


def test_degradation_detects_rising_lap_times():
    # Lap times growing 0.5 s/lap → "degrading"
    samples = (_lap(1, 80.0) + _lap(2, 80.5) + _lap(3, 81.0)
               + _lap(4, 81.5) + _lap(5, 82.0))
    analysis = analyze_session(samples)
    deg = analyze_tire_degradation(analysis.laps)
    assert deg.laptime_dropoff_per_lap is not None
    assert deg.laptime_dropoff_per_lap == pytest.approx(0.5, abs=0.05)
    assert deg.verdict in ("degrading", "cliff")


def test_degradation_says_fresh_for_flat_session():
    samples = _lap(1, 80.0) + _lap(2, 80.0) + _lap(3, 80.0)
    analysis = analyze_session(samples)
    deg = analyze_tire_degradation(analysis.laps)
    assert deg.laptime_dropoff_per_lap == pytest.approx(0.0, abs=1e-6)
    assert deg.verdict == "fresh"


def test_temp_drift_captured_in_per_lap_rows():
    samples = (_lap(1, 80.0, tire_peak=90.0)
               + _lap(2, 80.1, tire_peak=95.0)
               + _lap(3, 80.2, tire_peak=100.0))
    analysis = analyze_session(samples)
    deg = analyze_tire_degradation(analysis.laps)
    assert deg.temp_drift_per_lap is not None
    assert deg.temp_drift_per_lap > 0  # rising peak temps


def test_degradation_handles_no_complete_laps():
    deg = analyze_tire_degradation([])
    assert deg.n_laps_used == 0
    assert deg.verdict == "insufficient data"
