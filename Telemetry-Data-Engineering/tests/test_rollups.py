"""Tests for pipelines.processing.rollups."""

from __future__ import annotations
import pytest

from backend.database.sqlite_store import SqliteStore
from pipelines.processing.rollups import build_lap_metrics, persist_lap_metrics
from tests.test_lap_summary import _lap


def test_lap_metrics_one_row_per_complete_lap():
    samples = _lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.5) + _lap(4, 5.0)
    rows = build_lap_metrics(samples, session_id="t")
    # lap 4 is in-progress → still appears with is_complete=False
    assert {r.lap for r in rows} == {1, 2, 3, 4}
    incompletes = [r for r in rows if not r.is_complete]
    assert len(incompletes) == 1 and incompletes[0].lap == 4


def test_lap_metrics_carry_sectors_and_kpis():
    rows = build_lap_metrics(_lap(1, 80.0) + _lap(2, 80.0),
                              session_id="t", n_sectors=3)
    lp = rows[0]
    assert lp.sector_1 is not None and lp.sector_2 is not None and lp.sector_3 is not None
    assert lp.max_speed_kmh > lp.avg_speed_kmh > 0
    assert 0.0 <= lp.full_throttle_pct <= 100.0


def test_persist_lap_metrics_roundtrip(tmp_path):
    store = SqliteStore(tmp_path / "rollup.db")
    from backend.telemetry.schema import SessionInfo
    store.upsert_session(SessionInfo(session_id="t"))
    rows = build_lap_metrics(_lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.5),
                              session_id="t")
    n = persist_lap_metrics(store, rows)
    assert n == len(rows)
    fetched = store.list_lap_metrics("t")
    assert len(fetched) == len(rows)
    assert {r.lap for r in fetched} == {r.lap for r in rows}


def test_upsert_overwrites_on_second_run(tmp_path):
    store = SqliteStore(tmp_path / "rollup.db")
    from backend.telemetry.schema import SessionInfo
    store.upsert_session(SessionInfo(session_id="t"))
    persist_lap_metrics(store, build_lap_metrics(
        _lap(1, 80.0) + _lap(2, 80.0), session_id="t"))
    # second pass with different lap times
    persist_lap_metrics(store, build_lap_metrics(
        _lap(1, 78.0) + _lap(2, 79.0), session_id="t"))
    fetched = store.list_lap_metrics("t")
    # still one row per lap (no duplicates)
    assert len(fetched) == 2
    # new lap-time wins
    by_lap = {r.lap: r for r in fetched}
    assert by_lap[1].lap_time == pytest.approx(78.0, abs=0.05)
