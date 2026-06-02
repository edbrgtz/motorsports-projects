"""Tests for the Stage-6 /status integration endpoint."""

from __future__ import annotations
import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.telemetry.schema import SessionInfo, TelemetrySample
from tests.test_lap_summary import _lap


def _app(tmp_path: Path, *, monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.delenv("CAN_BUS_SPEC", raising=False)
    return create_app(
        db_path=tmp_path / "s.db", session_id="t",
        hz=10.0, csv_path=None, duration_s=1.0,
        autostart=False,
    )


def test_status_returns_top_level_shape(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch=monkeypatch)
    with TestClient(app) as c:
        r = c.get("/status")
        assert r.status_code == 200
        j = r.json()
        assert j["status"] in ("ok", "degraded")
        assert "platform" in j
        for stage in ("telemetry_stream", "data_pipeline",
                       "can_bus", "predictive_models",
                       "health_supervisor"):
            assert stage in j["platform"]


def test_status_degraded_when_supervisor_has_not_ticked(tmp_path, monkeypatch):
    """With autostart=False the supervisor never ticks → status=degraded."""
    app = _app(tmp_path, monkeypatch=monkeypatch)
    with TestClient(app) as c:
        j = c.get("/status").json()
        assert j["status"] == "degraded"
        assert j["platform"]["health_supervisor"]["supervisor_ticking"] is False


def test_status_reports_can_disabled_when_env_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("CAN_BUS_SPEC", raising=False)
    app = _app(tmp_path)
    with TestClient(app) as c:
        j = c.get("/status").json()
        assert j["platform"]["can_bus"]["enabled"] is False


def test_status_reports_session_count_after_ingest(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch=monkeypatch)
    store = app.state.store
    store.upsert_session(SessionInfo(session_id="foo"))
    with TestClient(app) as c:
        j = c.get("/status").json()
        assert j["platform"]["data_pipeline"]["session_count"] >= 1


def test_status_picks_up_latest_pipeline_run(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch=monkeypatch)
    store = app.state.store
    # Seed samples + run the pipeline
    sid = "p"
    store.upsert_session(SessionInfo(session_id=sid))
    for s in _lap(1, 80.0) + _lap(2, 80.0) + _lap(3, 80.0):
        d = s.model_dump()
        d["session_id"] = sid
        store.append_sample(TelemetrySample(**d))

    from pipelines.pipeline import run_pipeline_from_repo
    run_pipeline_from_repo(store, sid, source="test")

    with TestClient(app) as c:
        j = c.get("/status").json()
        latest = j["platform"]["data_pipeline"]["latest_pipeline_run"]
        assert latest is not None
        assert latest["session_id"] == sid
        assert latest["status"] == "ok"


def test_status_picks_up_active_critical_alert(tmp_path, monkeypatch):
    app = _app(tmp_path, monkeypatch=monkeypatch)
    sup = app.state.health
    sup.inject(sensor_failures=3)
    loop = asyncio.new_event_loop()
    for _ in range(3):
        loop.run_until_complete(sup._tick_once())
    with TestClient(app) as c:
        j = c.get("/status").json()
        # The sensor_failures rule is critical → status should be degraded
        actives = j["platform"]["health_supervisor"]["active_alerts"]
        assert any(a["rule_id"] == "sensor_failures" for a in actives)
        assert j["status"] == "degraded"
