"""Tests for the Stage-4 REST surface: CSV upload, pipeline run, queries."""

from __future__ import annotations
import io
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.telemetry.schema import TelemetrySample
from tests.test_lap_summary import _lap


def _app(tmp_path: Path):
    return create_app(
        db_path=tmp_path / "ingest.db", session_id="test",
        hz=10.0, csv_path=None, duration_s=1.0,
        autostart=False,
    )


def _seed(app, sid="test", n_laps=3):
    """Write a few clean laps directly via the store."""
    store = app.state.store
    samples = []
    for i in range(1, n_laps + 1):
        samples.extend(_lap(i, 80.0 + 0.5 * (i - 1)))
    for s in samples:
        d = s.model_dump()
        d["session_id"] = sid
        store.append_sample(TelemetrySample(**d))


def test_post_pipelines_run_materialises_metrics(tmp_path):
    app = _app(tmp_path)
    _seed(app)
    with TestClient(app) as c:
        r = c.post("/pipelines/run?session_id=test")
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["status"] == "ok"
        assert j["n_lap_metrics"] >= 2

        # Now query the materialised tables back out
        lm = c.get("/sessions/test/lap-metrics").json()
        assert lm["count"] >= 2
        ev = c.get("/sessions/test/events").json()
        assert ev["count"] >= 1


def test_post_pipelines_run_404_for_unknown_session(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.post("/pipelines/run?session_id=missing")
        assert r.status_code == 404


def test_post_ingest_csv_full_pipeline(tmp_path):
    """Build a tiny CSV, post it, expect a session to be created and
    lap_metrics rows materialised."""
    csv = (
        "timestamp,speed_ms,rpm,gear,throttle,brake,distance_m,lap\n"
        + "\n".join(
            f"{i*0.1},50.0,8000.0,4,1.0,0.0,{i*5.0},1"
            for i in range(40)
        )
        + "\n"
        + "\n".join(
            f"{4.0 + i*0.1},50.0,8000.0,4,1.0,0.0,{200.0 + i*5.0},2"
            for i in range(40)
        )
        + "\n"
    )
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.post(
            "/ingest/csv?session_id=csvtest",
            files={"file": ("trace.csv", csv, "text/csv")},
        )
        assert r.status_code == 200, r.text
        j = r.json()
        assert j["status"] == "ok"
        # session created
        sessions = c.get("/sessions").json()
        assert any(s["session_id"] == "csvtest" for s in sessions)
        # lap_metrics persisted
        lm = c.get("/sessions/csvtest/lap-metrics").json()
        assert lm["count"] >= 1


def test_post_ingest_csv_rejects_empty(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.post(
            "/ingest/csv?session_id=empty",
            files={"file": ("empty.csv", b"", "text/csv")},
        )
        assert r.status_code == 400


def test_pipelines_runs_history(tmp_path):
    app = _app(tmp_path)
    _seed(app)
    with TestClient(app) as c:
        c.post("/pipelines/run?session_id=test")
        c.post("/pipelines/run?session_id=test")
        j = c.get("/pipelines/runs").json()
        assert j["count"] >= 2
        for run in j["runs"]:
            assert run["status"] in ("ok", "failed")


def test_events_endpoint_filterable_by_kind(tmp_path):
    app = _app(tmp_path)
    _seed(app)
    with TestClient(app) as c:
        c.post("/pipelines/run?session_id=test")
        all_ev = c.get("/sessions/test/events").json()
        ls = c.get("/sessions/test/events?kind=lap_start").json()
        assert ls["count"] <= all_ev["count"]
        if ls["events"]:
            assert all(e["kind"] == "lap_start" for e in ls["events"])
