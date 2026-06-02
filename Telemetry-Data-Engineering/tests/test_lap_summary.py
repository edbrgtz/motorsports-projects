"""Tests for analytics.lap_analysis.lap_summary."""

from __future__ import annotations
import pytest

from backend.telemetry.schema import TelemetrySample
from analytics.lap_analysis.lap_summary import analyze_session, compare_laps


def _lap(lap_num: int, lap_time: float, *, n: int = 60,
         base_speed: float = 50.0, max_speed: float = 80.0,
         tire_peak: float = 100.0) -> list[TelemetrySample]:
    """Synthesize one lap of `n` samples with a triangular speed profile."""
    out = []
    t0 = (lap_num - 1) * (lap_time + 1.0)
    for i in range(n):
        prog = i / (n - 1)
        # triangular: ramps up then back down → max in the middle
        speed_ms = base_speed + (max_speed - base_speed) * (1 - abs(2 * prog - 1))
        thr = 1.0 if prog < 0.5 else 0.3
        brk = 0.0 if prog < 0.6 else 0.5
        out.append(TelemetrySample(
            session_id="test",
            timestamp=t0 + prog * lap_time,
            speed=speed_ms, rpm=4000 + 9000 * (speed_ms / max_speed),
            gear=4, throttle=thr, brake=brk,
            distance=prog * 3000.0,
            tire_temp_fl=tire_peak - 5,
            tire_temp_fr=tire_peak,
            tire_temp_rl=tire_peak - 8,
            tire_temp_rr=tire_peak - 2,
            battery_soc=0.9 - 0.05 * (lap_num - 1),
            lap=lap_num,
        ))
    return out


def test_empty_session_returns_empty_analysis():
    a = analyze_session([])
    assert a.laps == []
    assert a.fastest_lap is None
    assert a.optimal_lap_time is None


def test_three_laps_picks_fastest():
    samples = _lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.2) + _lap(4, 10.0)
    a = analyze_session(samples, session_id="test")
    # lap 4 is the in-progress lap (last), should not be marked best
    assert a.fastest_lap is not None
    assert a.fastest_lap.lap == 2
    assert a.fastest_lap.is_best is True
    assert a.fastest_lap.lap_time == pytest.approx(79.5, abs=0.01)
    # 4 laps total, lap 4 marked incomplete
    incompletes = [lp for lp in a.laps if not lp.is_complete]
    assert len(incompletes) == 1
    assert incompletes[0].lap == 4


def test_sectors_split_lap_into_three():
    a = analyze_session(_lap(1, 60.0) + _lap(2, 60.0) + _lap(3, 60.0),
                        n_sectors=3)
    lap = a.laps[0]
    assert lap.sectors and len(lap.sectors) == 3
    # times sum back roughly to lap time
    assert sum(s.time for s in lap.sectors) == pytest.approx(lap.lap_time, abs=0.5)


def test_optimal_lap_is_sum_of_best_sectors():
    a = analyze_session(_lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.2),
                        n_sectors=3)
    assert a.optimal_lap_time is not None
    # optimal ≤ best, gap_to_optimal ≥ 0
    assert a.optimal_lap_time <= a.fastest_lap.lap_time + 1e-6
    assert a.gap_to_optimal_s >= -1e-6


def test_lap_metrics_capture_expected_ranges():
    a = analyze_session(_lap(1, 80.0) + _lap(2, 80.0))
    lap = a.laps[0]
    assert lap.max_speed_kmh > lap.min_speed_kmh
    assert 0.0 <= lap.full_throttle_pct <= 100.0
    assert 0.0 <= lap.braking_pct <= 100.0
    assert lap.max_tire_temp is not None
    assert lap.avg_battery_soc is not None


def test_compare_laps_emits_delta_and_per_sector():
    a = analyze_session(_lap(1, 80.0) + _lap(2, 78.0) + _lap(3, 80.0))
    cmp = compare_laps(a, 1, 2)
    assert cmp is not None
    # lap 2 was faster, so time_delta = B − A < 0
    assert cmp.time_delta < 0
    assert len(cmp.sector_deltas) == a.n_sectors


def test_compare_laps_unknown_returns_none():
    a = analyze_session(_lap(1, 80.0) + _lap(2, 80.0))
    assert compare_laps(a, 1, 99) is None
