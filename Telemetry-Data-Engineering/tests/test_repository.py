"""Tests for the storage abstraction: factory + repository protocol."""

from __future__ import annotations
import time
import pytest

from backend.database.factory import get_store
from backend.database.repository import (
    IngestRun, LapMetric, SessionEvent, TelemetryRepository,
)
from backend.database.sqlite_store import SqliteStore
from backend.telemetry.schema import SessionInfo


def test_sqlite_store_satisfies_repository_protocol(tmp_path):
    store = SqliteStore(tmp_path / "p.db")
    assert isinstance(store, TelemetryRepository)


def test_factory_returns_sqlite_for_path(tmp_path):
    store = get_store(str(tmp_path / "p.db"))
    assert isinstance(store, SqliteStore)


def test_factory_returns_sqlite_for_sqlite_scheme(tmp_path):
    url = f"sqlite:///{tmp_path}/q.db"
    store = get_store(url)
    assert isinstance(store, SqliteStore)


def test_factory_in_memory():
    store = get_store("sqlite:///:memory:")
    assert isinstance(store, SqliteStore)


def test_factory_rejects_unknown_scheme():
    with pytest.raises(ValueError, match="unsupported"):
        get_store("redis://localhost:6379/0")


def test_lap_metrics_upsert_and_list(tmp_path):
    store = SqliteStore(tmp_path / "lm.db")
    store.upsert_session(SessionInfo(session_id="t"))
    rows = [
        LapMetric(session_id="t", lap=1, lap_time=80.0,
                  sector_1=20.0, sector_2=30.0, sector_3=30.0,
                  max_speed_kmh=300.0, samples=100, is_complete=True),
        LapMetric(session_id="t", lap=2, lap_time=79.0,
                  sector_1=19.5, sector_2=30.0, sector_3=29.5,
                  max_speed_kmh=305.0, samples=100, is_complete=True,
                  is_best=True),
    ]
    n = store.upsert_lap_metrics(rows)
    assert n == 2
    fetched = store.list_lap_metrics("t")
    assert len(fetched) == 2
    by_lap = {r.lap: r for r in fetched}
    assert by_lap[2].is_best is True


def test_events_insert_and_filter(tmp_path):
    store = SqliteStore(tmp_path / "ev.db")
    store.upsert_session(SessionInfo(session_id="t"))
    events = [
        SessionEvent(session_id="t", timestamp=1.0, lap=1, kind="lap_start"),
        SessionEvent(session_id="t", timestamp=10.0, lap=1, kind="hard_brake",
                     payload={"from": 0.05, "to": 0.8}),
        SessionEvent(session_id="t", timestamp=80.0, lap=2, kind="lap_start"),
    ]
    n = store.insert_events(events)
    assert n == 3
    all_e = store.list_events("t")
    assert len(all_e) == 3
    only_hb = store.list_events("t", kind="hard_brake")
    assert len(only_hb) == 1
    assert only_hb[0].payload["to"] == 0.8


def test_ingest_runs_lifecycle(tmp_path):
    store = SqliteStore(tmp_path / "ir.db")
    run_id = store.start_ingest_run(IngestRun(
        session_id="t", source="test",
        started_at=time.time(), status="running",
        n_samples_in=100,
    ))
    assert isinstance(run_id, int) and run_id > 0
    store.finish_ingest_run(
        run_id, status="ok",
        n_samples_out=98, n_lap_metrics=3, n_events=12,
        notes="all good",
    )
    runs = store.list_ingest_runs(limit=5)
    assert runs and runs[0].id == run_id
    assert runs[0].status == "ok"
    assert runs[0].n_samples_out == 98
