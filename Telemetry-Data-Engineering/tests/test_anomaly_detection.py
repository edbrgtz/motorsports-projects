"""Tests for analytics.anomaly_detection.detector."""

from __future__ import annotations
import pytest

from backend.telemetry.schema import TelemetrySample
from analytics.anomaly_detection.detector import (
    AnomalyDetector, analyze_anomalies, BOUNDS,
)


def _sample(t: float = 0.0, **kw) -> TelemetrySample:
    base = dict(session_id="t", timestamp=t, speed=50.0, rpm=8000.0,
                gear=4, throttle=0.5, brake=0.0, distance=0.0, lap=1)
    base.update(kw)
    return TelemetrySample(**base)


def test_bounds_violation_flagged():
    det = AnomalyDetector()
    flags = det.check(_sample(rpm=50000.0))
    assert any(a.channel == "rpm" and a.kind == "out_of_bounds" for a in flags)


def test_negative_speed_flagged():
    det = AnomalyDetector()
    flags = det.check(_sample(speed=-5.0))
    assert any(a.channel == "speed" and a.kind == "out_of_bounds" for a in flags)


def test_in_bounds_sample_produces_no_anomaly():
    det = AnomalyDetector()
    # First sample seeds the rolling window; should never spike on its own.
    assert det.check(_sample()) == []


def test_no_spike_until_buffer_is_full_enough():
    det = AnomalyDetector(window=10, z_threshold=4.0, min_for_z=5)
    # First few samples shouldn't fire, even with a huge jump.
    for i in range(4):
        det.check(_sample(t=i, rpm=8000.0))
    flags = det.check(_sample(t=5, rpm=20000.0 - 1))  # under bounds, big z
    # before min_for_z is satisfied, only out_of_bounds can fire
    assert all(a.kind != "spike" for a in flags)


def test_spike_detected_after_window_seeded():
    det = AnomalyDetector(window=20, z_threshold=4.0, min_for_z=8)
    for i in range(20):
        det.check(_sample(t=i, rpm=8000.0 + (i % 2)))   # very low variance
    flags = det.check(_sample(t=21, rpm=14000.0))       # big jump, in-bounds
    assert any(a.channel == "rpm" and a.kind == "spike" for a in flags)
    spike = next(a for a in flags if a.kind == "spike" and a.channel == "rpm")
    assert spike.z_score is not None and abs(spike.z_score) >= 4.0


def test_throttle_change_is_not_a_spike():
    """Throttle is intentional — should NOT trigger z-score even on a jump."""
    det = AnomalyDetector(window=20, z_threshold=4.0, min_for_z=4)
    for i in range(20):
        det.check(_sample(t=i, throttle=0.5))
    flags = det.check(_sample(t=21, throttle=1.0))
    # throttle never goes through the z-score detector, only bounds.
    assert all(a.channel != "throttle" or a.kind != "spike" for a in flags)


def test_batch_runs_full_session():
    samples = [_sample(t=i, rpm=8000.0 + (i % 5)) for i in range(30)]
    samples.append(_sample(t=99, rpm=80000.0))    # bounds break (also a spike)
    anomalies = analyze_anomalies(samples)
    assert anomalies
    # The final sample triggers BOTH a bounds violation and a spike against
    # the tight rolling window — both should be present, in that order.
    kinds = {(a.channel, a.kind) for a in anomalies}
    assert ("rpm", "out_of_bounds") in kinds
    assert ("rpm", "spike") in kinds


def test_bounds_table_covers_required_channels():
    # The brief calls out "impossible values" — these are the channels
    # downstream dashboards assume are bounded.
    for ch in ("speed", "rpm", "throttle", "brake", "battery_soc"):
        assert ch in BOUNDS
