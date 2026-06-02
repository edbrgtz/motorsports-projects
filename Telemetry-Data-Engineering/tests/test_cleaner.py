"""Tests for pipelines.cleaning.cleaner."""

from __future__ import annotations
import math
import pandas as pd
import pytest

from backend.telemetry.schema import TelemetrySample
from pipelines.cleaning.cleaner import (
    clean_samples, clean_dataframe, samples_to_df,
)


def _ok(t: float, **kw) -> TelemetrySample:
    base = dict(session_id="t", timestamp=t,
                speed=50.0, rpm=8000.0, gear=4,
                throttle=0.5, brake=0.0, distance=t * 50.0, lap=1)
    base.update(kw)
    return TelemetrySample(**base)


def test_clean_no_op_on_clean_input():
    samples = [_ok(t=i * 0.1) for i in range(10)]
    cleaned, stats = clean_samples(samples)
    assert len(cleaned) == 10
    assert stats.n_dropped_duplicates == 0
    assert stats.n_dropped_bounds == 0
    assert stats.n_clipped_inputs == 0


def test_dedup_timestamps_keeps_last_write():
    """Two samples with the same timestamp → keep the one with the
    later write (the second insert)."""
    rows = [
        _ok(t=1.0, speed=10.0).model_dump(),
        _ok(t=1.0, speed=20.0).model_dump(),     # duplicate ts → wins
        _ok(t=2.0, speed=30.0).model_dump(),
    ]
    df = pd.DataFrame(rows)
    cleaned, stats = clean_dataframe(df)
    assert stats.n_dropped_duplicates == 1
    assert len(cleaned) == 2
    assert cleaned[0].timestamp == 1.0
    assert cleaned[0].speed == 20.0


def test_forward_fill_short_gaps_in_optional_channels():
    rows = [
        _ok(t=0.0, distance=0.0).model_dump() | {"battery_soc": 0.9},
        _ok(t=0.1).model_dump() | {"battery_soc": None},
        _ok(t=0.2).model_dump() | {"battery_soc": None},
        _ok(t=0.3).model_dump() | {"battery_soc": 0.7},
    ]
    df = pd.DataFrame(rows)
    cleaned, stats = clean_dataframe(df, max_gap=3)
    assert stats.n_filled_gaps >= 1
    socs = [s.battery_soc for s in cleaned]
    assert all(v is not None for v in socs)


def test_long_gaps_are_not_filled():
    """A 5-row gap with max_gap=2 must leave some Nones intact."""
    rows = [
        _ok(t=0.0).model_dump() | {"battery_soc": 0.9},
        _ok(t=0.1).model_dump() | {"battery_soc": None},
        _ok(t=0.2).model_dump() | {"battery_soc": None},
        _ok(t=0.3).model_dump() | {"battery_soc": None},
        _ok(t=0.4).model_dump() | {"battery_soc": None},
        _ok(t=0.5).model_dump() | {"battery_soc": None},
    ]
    df = pd.DataFrame(rows)
    cleaned, _ = clean_dataframe(df, max_gap=2)
    nulls = sum(1 for s in cleaned if s.battery_soc is None)
    assert nulls >= 3        # only the first two NaNs were filled


def test_drops_rows_missing_required_fields():
    df = pd.DataFrame([
        _ok(t=0.0).model_dump(),
        {"session_id": "t", "timestamp": 1.0,
         "speed": float("nan"), "rpm": 5000.0, "gear": 3,
         "throttle": 0.5, "brake": 0.0, "lap": 1},
        _ok(t=2.0).model_dump(),
    ])
    cleaned, stats = clean_dataframe(df)
    assert stats.n_dropped_missing_required == 1
    assert len(cleaned) == 2


def test_drops_rows_with_bounds_violations():
    samples = [
        _ok(t=0.0),
        _ok(t=1.0, rpm=50000.0),       # > BOUNDS["rpm"][1] → dropped
        _ok(t=2.0, speed=-5.0),        # negative speed → dropped
        _ok(t=3.0),
    ]
    cleaned, stats = clean_samples(samples)
    assert stats.n_dropped_bounds == 2
    assert len(cleaned) == 2


def test_clips_pedal_inputs_into_range():
    rows = [
        _ok(t=0.0).model_dump(),
        _ok(t=1.0).model_dump() | {"throttle": 1.4, "brake": -0.2},
    ]
    df = pd.DataFrame(rows)
    cleaned, stats = clean_dataframe(df)
    assert stats.n_clipped_inputs >= 2
    assert all(0.0 <= s.throttle <= 1.0 for s in cleaned)
    assert all(0.0 <= s.brake <= 1.0 for s in cleaned)


def test_empty_input_returns_empty_output():
    cleaned, stats = clean_samples([])
    assert cleaned == []
    assert stats.n_in == 0 and stats.n_out == 0
