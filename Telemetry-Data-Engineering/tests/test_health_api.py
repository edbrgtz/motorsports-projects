"""End-to-end tests for the Stage 5C health REST + WS endpoints."""

from __future__ import annotations
import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.health.schema import AlertState, HealthSnapshot, Severity
from backend.health.rules import HealthRule


def _app(tmp_path: Path):
    return create_app(
        db_path=tmp_path / "h.db", session_id="t",
        hz=10.0, csv_path=None, duration_s=1.0,
        autostart=False,
    )


def test_health_metrics_503_before_first_tick(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.get("/health/metrics")
        # autostart=False → supervisor never ticked; should be 503
        assert r.status_code == 503


def test_health_rules_endpoint_lists_defaults(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.get("/health/rules")
        assert r.status_code == 200
        ids = {x["id"] for x in r.json()["rules"]}
        assert {"cpu_high", "gpu_warm", "camera_latency_warn",
                "sensor_failures", "stream_stalled"}.issubset(ids)


def test_inject_endpoint_pushes_external_metric(tmp_path):
    app = _app(tmp_path)
    sup = app.state.health
    with TestClient(app) as c:
        # Drive a tick once so we have a snapshot.
        asyncio.new_event_loop().run_until_complete(sup._tick_once())
        # Inject a fault.
        r = c.post("/health/inject",
                    json={"camera_latency_ms": 150.0,
                          "sensor_failures": 2})
        assert r.status_code == 200
        assert "camera_latency_ms" in r.json()["injected"]
        # Tick once more — the injection should show up.
        asyncio.new_event_loop().run_until_complete(sup._tick_once())
        snap = c.get("/health/metrics").json()
        assert snap["camera_latency_ms"] == 150.0
        assert snap["sensor_failures"] == 2


def test_alerts_active_after_critical_injection(tmp_path):
    app = _app(tmp_path)
    sup = app.state.health
    with TestClient(app) as c:
        # sensor_failures rule fires after 2 consecutive ticks
        sup.inject(sensor_failures=3)
        loop = asyncio.new_event_loop()
        for _ in range(3):
            loop.run_until_complete(sup._tick_once())
        r = c.get("/health/alerts/active")
        assert r.status_code == 200
        ids = [a["rule_id"] for a in r.json()["alerts"]]
        assert "sensor_failures" in ids


def test_watchdog_reset_endpoint(tmp_path):
    app = _app(tmp_path)
    sup = app.state.health
    sup.watchdog.state.restarts = 2
    sup.watchdog.state.fail_safe = True
    with TestClient(app) as c:
        r = c.post("/health/watchdog/reset")
        assert r.status_code == 200
        j = r.json()
        assert j["restarts"] == 0
        assert j["fail_safe"] is False


def test_state_endpoint_returns_watchdog_dict(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.get("/health/state")
        assert r.status_code == 200
        j = r.json()
        assert "fail_safe" in j and "restarts" in j
