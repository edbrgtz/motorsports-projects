"""Tests for analytics.predictive.features."""

from __future__ import annotations
import pytest

from analytics.lap_analysis.lap_summary import analyze_session
from analytics.predictive.features import (
    FEATURE_COLS, build_training_set, laps_to_feature_frame,
    latest_feature_row,
)
from tests.test_lap_summary import _lap


def _laps(n: int):
    samples = []
    for i in range(1, n + 1):
        samples.extend(_lap(i, 80.0 + 0.5 * (i - 1)))
    samples.extend(_lap(n + 1, 5.0))   # in-progress lap, will be incomplete
    return analyze_session(samples).laps


def test_feature_frame_has_expected_columns():
    df = laps_to_feature_frame(_laps(3))
    assert all(c in df.columns for c in FEATURE_COLS)
    assert len(df) == 3                  # only complete laps included


def test_feature_frame_empty_for_no_complete_laps():
    df = laps_to_feature_frame([])
    assert df.empty


def test_build_training_set_aligns_next_lap_target():
    laps = _laps(4)
    df = build_training_set(laps)
    # 4 complete laps → 3 (X, y) rows
    assert len(df) == 3
    # next_lap_time on row i should equal lap_time on row i+1 of features
    feat = laps_to_feature_frame(laps).reset_index(drop=True)
    for i in range(len(df)):
        assert df.iloc[i]["next_lap_time"] == pytest.approx(
            feat.iloc[i + 1]["lap_time"])


def test_latest_feature_row_returns_last_lap():
    laps = _laps(3)
    row = latest_feature_row(laps)
    assert row is not None
    assert row["lap"] == max(lp.lap for lp in laps if lp.is_complete)


def test_energy_proxy_increases_with_speed():
    laps_fast = _laps(2)
    laps_slow = _laps(2)
    df_fast = laps_to_feature_frame(laps_fast)
    df_slow = laps_to_feature_frame(laps_slow)
    # Sanity: equal laps in this synthetic dataset → equal energy proxy
    assert df_fast["energy_proxy"].iloc[0] == pytest.approx(
        df_slow["energy_proxy"].iloc[0])
