"""Tests for analytics.driver.consistency."""

from __future__ import annotations
import math
import pytest

from backend.telemetry.schema import TelemetrySample
from analytics.driver.consistency import (
    lap_time_consistency, population_std, driver_consistency,
    _consistency_score,
)
from analytics.lap_analysis.lap_summary import analyze_session
from tests.test_lap_summary import _lap


def test_population_std_matches_formula():
    xs = [2.0, 4.0, 4.0, 4.0, 5.0, 5.0, 7.0, 9.0]
    mu = sum(xs) / len(xs)              # 5.0
    expected = math.sqrt(sum((x - mu) ** 2 for x in xs) / len(xs))
    assert population_std(xs) == pytest.approx(expected, rel=1e-9)


def test_population_std_zero_for_constant_input():
    assert population_std([7.0, 7.0, 7.0]) == 0.0


def test_lap_time_consistency_needs_two_laps():
    assert lap_time_consistency([60.0]) is None


def test_lap_time_consistency_reports_sigma_and_cv():
    rep = lap_time_consistency([60.0, 60.5, 60.2, 60.1])
    assert rep is not None
    assert rep.n_laps == 4
    assert rep.mean_lap_time == pytest.approx(60.2)
    assert rep.std_dev > 0
    assert rep.cv_pct == pytest.approx(100.0 * rep.std_dev / rep.mean_lap_time)
    assert rep.spread == pytest.approx(0.5)


def test_driver_consistency_top_score_for_smooth_input():
    # Three laps that are nearly identical → CV ≈ 0
    samples = _lap(1, 80.0) + _lap(2, 80.0) + _lap(3, 80.0)
    analysis = analyze_session(samples)
    res = driver_consistency(samples, analysis.laps)
    assert res is not None
    assert res.lap_times.std_dev < 1e-3
    # 80s laps with smooth ramps → high consistency score (>= 70)
    assert res.score >= 70.0


def test_driver_consistency_punishes_noisy_pedals():
    """Wildly jittery throttle should produce higher |d/dt| and a *worse*
    score than a clean run with otherwise identical lap times."""
    clean = _lap(1, 80.0) + _lap(2, 80.0) + _lap(3, 80.0)
    noisy = []
    for i, s in enumerate(clean):
        d = s.model_dump()
        d["throttle"] = 0.05 if i % 2 == 0 else 0.95
        noisy.append(TelemetrySample(**d))
    analysis_c = analyze_session(clean)
    analysis_n = analyze_session(noisy)
    res_c = driver_consistency(clean, analysis_c.laps)
    res_n = driver_consistency(noisy, analysis_n.laps)
    assert res_c is not None and res_n is not None
    # noisy must register higher pedal jerk and not exceed clean's score
    assert res_n.throttle.avg_abs_rate > res_c.throttle.avg_abs_rate
    assert res_n.score <= res_c.score


def test_consistency_score_bounds():
    """0..100 with a soft slope; checks the boundary behaviour."""
    assert _consistency_score(0.0, 0.0, 0.0) == 100.0
    assert _consistency_score(99.0, 99.0, 99.0) == 0.0
    mid = _consistency_score(1.5, 7.0, 7.0)
    assert 0.0 <= mid <= 100.0


def test_single_lap_returns_none():
    samples = _lap(1, 80.0)
    analysis = analyze_session(samples)
    assert driver_consistency(samples, analysis.laps) is None
