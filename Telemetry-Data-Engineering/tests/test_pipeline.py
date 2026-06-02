"""End-to-end pipeline tests (cleaning → processing → store)."""

from __future__ import annotations
import pytest

from backend.database.sqlite_store import SqliteStore
from backend.telemetry.schema import SessionInfo, TelemetrySample
from pipelines.pipeline import run_pipeline, run_pipeline_from_repo
from tests.test_lap_summary import _lap


def _store(tmp_path):
    s = SqliteStore(tmp_path / "pipe.db")
    s.upsert_session(SessionInfo(session_id="p"))
    return s


def test_run_pipeline_persists_everything(tmp_path):
    store = _store(tmp_path)
    samples = _lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.5)
    result = run_pipeline(store, samples, session_id="p", source="test")
    assert result.status == "ok"
    assert result.n_samples_out > 0
    assert result.n_lap_metrics >= 2
    assert result.run_id is not None

    # samples table populated
    assert store.sample_count("p") == result.n_samples_out
    # lap_metrics populated and at least one is_best
    lm = store.list_lap_metrics("p")
    assert lm
    assert any(r.is_best for r in lm)
    # ingest_runs records the work
    runs = store.list_ingest_runs()
    assert runs and runs[0].status == "ok"


def test_run_pipeline_idempotent_on_rerun(tmp_path):
    store = _store(tmp_path)
    samples = _lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.5)
    run_pipeline(store, samples, session_id="p", source="test")
    before = store.list_lap_metrics("p")
    # Re-run from the repo — counts should match
    res = run_pipeline_from_repo(store, "p")
    assert res.status == "ok"
    after = store.list_lap_metrics("p")
    assert len(before) == len(after)


def test_run_pipeline_drops_bad_rows(tmp_path):
    store = _store(tmp_path)
    samples = _lap(1, 80.0) + _lap(2, 80.0)
    # Inject one out-of-bounds sample mid-stream
    bad = TelemetrySample(
        session_id="p", timestamp=999.0, speed=200.0, rpm=999999.0,
        gear=4, throttle=0.0, brake=0.0, lap=1,
    )
    res = run_pipeline(store, samples + [bad], session_id="p", source="test")
    assert res.status == "ok"
    # the bad RPM violates bounds → not persisted
    samples_back = store.all_samples("p")
    assert all(s.rpm < 20000 for s in samples_back)


def test_run_pipeline_marks_single_best(tmp_path):
    store = _store(tmp_path)
    samples = _lap(1, 80.0) + _lap(2, 78.5) + _lap(3, 81.0)
    run_pipeline(store, samples, session_id="p", source="test")
    lm = store.list_lap_metrics("p")
    bests = [r for r in lm if r.is_best]
    assert len(bests) == 1
    assert bests[0].lap == 2


def test_run_pipeline_records_failure(tmp_path):
    store = _store(tmp_path)

    class BoomStore:
        """Wraps store but raises on lap_metrics write to simulate a fault."""
        def __getattr__(self, name):
            return getattr(store, name)

        def upsert_lap_metrics(self, rows):
            raise RuntimeError("disk full")

    res = run_pipeline(BoomStore(), _lap(1, 80.0) + _lap(2, 80.0),
                        session_id="p", source="test")
    assert res.status == "failed"
    assert "disk full" in (res.error or "")
    # The failure was recorded in ingest_runs
    runs = store.list_ingest_runs()
    assert runs and runs[0].status == "failed"
