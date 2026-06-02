"""Tests for analytics.predictive.models."""

from __future__ import annotations
from pathlib import Path

import pytest

from analytics.lap_analysis.lap_summary import analyze_session
from analytics.predictive.features import (
    build_training_set, latest_feature_row,
)
from analytics.predictive.models import (
    BatteryDepletionPredictor, LapTimePredictor, OverheatingPredictor,
    PredictorBundle, TireLifePredictor,
)
from tests.test_lap_summary import _lap


def _bundle_for(n_laps: int, lap_times=None, peak=None):
    """Build a trained PredictorBundle for `n_laps` synthetic laps."""
    samples = []
    for i in range(1, n_laps + 1):
        lt = lap_times[i - 1] if lap_times else 80.0 + 0.1 * (i - 1)
        tp = peak[i - 1] if peak else 100.0
        samples.extend(_lap(i, lt, tire_peak=tp))
    samples.extend(_lap(n_laps + 1, 5.0))     # in-progress
    laps = analyze_session(samples).laps
    df = build_training_set(laps)
    row = latest_feature_row(laps)
    return PredictorBundle.empty().fit(df), row


# -------- LapTimePredictor --------

def test_lap_time_falls_back_with_too_few_laps():
    bundle, row = _bundle_for(2)
    pred = bundle.lap_time.predict(row)
    assert pred.method == "fallback"
    assert pred.confidence < 0.5


def test_lap_time_trains_when_enough_laps():
    bundle, row = _bundle_for(8)
    pred = bundle.lap_time.predict(row)
    assert pred.method == "ridge"
    assert pred.value > 0
    assert 0.0 <= pred.confidence <= 1.0


def test_lap_time_save_load_roundtrip(tmp_path: Path):
    bundle, row = _bundle_for(8)
    f = tmp_path / "lap.joblib"
    bundle.lap_time.save(f)
    loaded = LapTimePredictor.load(f)
    p1 = bundle.lap_time.predict(row).value
    p2 = loaded.predict(row).value
    assert p1 == pytest.approx(p2)


# -------- TireLifePredictor --------

def test_tire_life_detects_degradation_slope():
    # 6 laps each 0.5 s slower than the last
    times = [80.0 + 0.5 * i for i in range(6)]
    bundle, _ = _bundle_for(6, lap_times=times)
    assert bundle.tire_life.slope_s_per_lap > 0.4
    assert bundle.tire_life.slope_s_per_lap < 0.6


def test_tire_life_predict_returns_positive_laps():
    times = [80.0 + 0.1 * i for i in range(5)]
    bundle, row = _bundle_for(5, lap_times=times)
    pred = bundle.tire_life.predict(row)
    assert pred.value >= 0
    assert pred.unit == "laps"


def test_tire_life_fallback_for_flat_session():
    # Identical laps → slope is ~0 → fallback heuristic.
    times = [80.0] * 4
    bundle, row = _bundle_for(4, lap_times=times)
    pred = bundle.tire_life.predict(row)
    assert pred.method == "fallback"


# -------- BatteryDepletionPredictor --------

def test_battery_depletion_with_no_data_returns_safe_default():
    # All laps_to_feature_frame produce avg_battery_soc, but with only
    # 1 complete lap we can't fit.
    bundle, row = _bundle_for(1)
    pred = bundle.battery.predict(row)
    assert pred.value >= 0
    assert pred.unit == "laps"


def test_battery_depletion_returns_finite_laps_when_slope_negative():
    bundle, row = _bundle_for(6)
    pred = bundle.battery.predict(row)
    # With the synthetic generator's drain pattern, we should see a
    # negative slope → finite laps left.
    assert pred.value >= 0
    assert pred.value < 1e6


# -------- OverheatingPredictor --------

def test_overheating_falls_back_with_few_laps():
    bundle, row = _bundle_for(2)
    pred = bundle.overheating.predict(row)
    assert pred.method == "fallback"
    assert "risk" in pred.inputs


def test_overheating_with_rising_temp_predicts_higher():
    # Tire peak temps rising 5 °C per lap.
    peak = [80.0 + 5.0 * i for i in range(8)]
    bundle, row = _bundle_for(8, peak=peak)
    pred = bundle.overheating.predict(row)
    assert pred.method == "ridge"
    assert pred.value > 80.0


# -------- bundle persistence --------

def test_predictor_bundle_save_load_roundtrip(tmp_path: Path):
    bundle, row = _bundle_for(6)
    bundle.save(tmp_path)
    loaded = PredictorBundle.load(tmp_path)
    p1 = bundle.lap_time.predict(row).value
    p2 = loaded.lap_time.predict(row).value
    assert p1 == pytest.approx(p2)
