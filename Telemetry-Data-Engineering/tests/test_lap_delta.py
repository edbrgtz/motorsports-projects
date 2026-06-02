"""Tests for the live lap-delta calculator."""

from __future__ import annotations
import math
import pytest

from analytics.lap_analysis.lap_delta import (
    LapDeltaCalculator, ReferenceLap, reference_from_samples,
)
from backend.telemetry.schema import TelemetrySample


def _sample(t: float, d: float, lap: int = 1, **kw) -> TelemetrySample:
    base = dict(speed=50.0, rpm=8000.0, gear=4, throttle=1.0, brake=0.0)
    base.update(kw)
    return TelemetrySample(
        session_id="test", timestamp=t, distance=d, lap=lap, **base,
    )


def test_no_delta_before_a_complete_lap():
    calc = LapDeltaCalculator()
    r = calc.update(_sample(0.0, 0.0, lap=1))
    assert r.delta is None
    assert r.reference_lap is None
    r = calc.update(_sample(1.0, 50.0, lap=1))
    assert r.delta is None


def test_first_completed_lap_becomes_the_reference():
    calc = LapDeltaCalculator()
    # lap 1, distance 0 → 1000m in 60 s
    for i in range(0, 61):
        calc.update(_sample(t=i, d=i * 1000.0 / 60.0, lap=1))
    # Cross start/finish into lap 2
    r = calc.update(_sample(t=61.0, d=0.0, lap=2))
    assert r.lap_completed is True
    assert r.completed_lap_time == pytest.approx(60.0, rel=0.02)
    assert r.new_best is True
    assert calc.reference is not None
    assert calc.reference.lap_number == 1


def test_delta_is_zero_when_pace_matches_reference():
    calc = LapDeltaCalculator()
    # reference: 60 s lap, linear distance
    for i in range(0, 61):
        calc.update(_sample(t=i, d=i * 100.0 / 6.0, lap=1))
    calc.update(_sample(t=61.0, d=0.0, lap=2))  # promote ref

    # Now drive lap 2 at the *same* pace as lap 1; delta should hover ~ 0.
    deltas = []
    for i in range(0, 30):
        r = calc.update(_sample(t=61.0 + i, d=i * 100.0 / 6.0, lap=2))
        if r.delta is not None and i > 0:
            deltas.append(r.delta)
    assert deltas, "expected non-empty delta series"
    assert max(abs(x) for x in deltas) < 0.05


def test_faster_lap_produces_negative_delta_and_new_best():
    calc = LapDeltaCalculator()
    # reference lap = 60 s
    for i in range(0, 61):
        calc.update(_sample(t=i, d=i * 100.0 / 6.0, lap=1))
    calc.update(_sample(t=61.0, d=0.0, lap=2))

    # 2nd lap, 10% faster → ~ -6 s at S/F
    for i in range(0, 56):
        # cover 1000 m in 54 s (faster)
        d = i * 1000.0 / 54.0
        r = calc.update(_sample(t=61.0 + i, d=d, lap=2))
        if r.delta is not None and d > 100:
            assert r.delta < 0, f"expected ahead-of-ref, got {r.delta:+.3f}"
    # close lap 2
    r = calc.update(_sample(t=61.0 + 55.0, d=0.0, lap=3))
    assert r.lap_completed is True
    assert r.new_best is True
    assert r.completed_lap_time < 60.0


def test_slower_lap_produces_positive_delta():
    calc = LapDeltaCalculator()
    for i in range(0, 61):
        calc.update(_sample(t=i, d=i * 100.0 / 6.0, lap=1))
    calc.update(_sample(t=61.0, d=0.0, lap=2))

    for i in range(1, 50):
        d = i * 800.0 / 60.0       # slower: less distance per second
        r = calc.update(_sample(t=61.0 + i, d=d, lap=2))
        if r.delta is not None and d > 100:
            assert r.delta > 0


def test_reference_from_samples():
    samples = [_sample(t=i * 0.5, d=i * 10.0, lap=1) for i in range(0, 21)]
    ref = reference_from_samples(samples)
    assert ref is not None
    assert ref.lap_number == 1
    assert ref.lap_time == pytest.approx(10.0)
    # halfway through the lap should be ~5 s
    assert ref.time_at_distance(100.0) == pytest.approx(5.0, rel=0.01)


def test_reference_interp_clamps_to_endpoints():
    ref = ReferenceLap(
        lap_number=1, lap_time=10.0,
        distances=__import__("numpy").asarray([0.0, 100.0]),
        elapsed=__import__("numpy").asarray([0.0, 10.0]),
    )
    assert ref.time_at_distance(-5.0) == 0.0
    assert ref.time_at_distance(200.0) == 10.0
    assert ref.time_at_distance(50.0) == pytest.approx(5.0)


def test_non_monotonic_distance_does_not_crash():
    calc = LapDeltaCalculator()
    calc.update(_sample(0.0, 0.0, lap=1))
    calc.update(_sample(0.1, 10.0, lap=1))
    # GPS-style noise: distance goes backward briefly
    r = calc.update(_sample(0.2, 9.5, lap=1))
    assert r is not None
    assert not math.isnan(r.lap_elapsed)
