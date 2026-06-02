"""End-to-end smoke tests for the FastAPI app.

We boot the app with autostart=False so the broadcaster doesn't actually
run — instead we drive it by hand, then check that REST + WebSocket both
report what we fed them.
"""

from __future__ import annotations
import asyncio
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.telemetry.schema import TelemetrySample


def _make_app(tmp_path: Path):
    db = tmp_path / "tel.db"
    return create_app(
        db_path=db, session_id="test",
        hz=10.0, csv_path=None, duration_s=2.0,
        autostart=False,
    )


def test_health_endpoint(tmp_path):
    with TestClient(_make_app(tmp_path)) as client:
        r = client.get("/health")
        assert r.status_code == 200
        j = r.json()
        assert j["status"] == "ok"
        assert j["session"] == "test"


def test_live_returns_503_until_first_sample(tmp_path):
    with TestClient(_make_app(tmp_path)) as client:
        r = client.get("/live")
        assert r.status_code == 503


def test_session_listing_includes_seeded_session(tmp_path):
    with TestClient(_make_app(tmp_path)) as client:
        r = client.get("/sessions")
        assert r.status_code == 200
        ids = [s["session_id"] for s in r.json()]
        assert "test" in ids


def test_samples_endpoint_returns_persisted_rows(tmp_path):
    app = _make_app(tmp_path)
    store = app.state.store
    # write a few samples directly
    for i in range(5):
        store.append_sample(TelemetrySample(
            session_id="test", timestamp=float(i),
            speed=20.0 + i, rpm=8000.0, gear=3, throttle=0.8, brake=0.0,
            distance=float(i * 10), lap=1,
        ))
    with TestClient(app) as client:
        r = client.get("/sessions/test/samples?limit=10")
        assert r.status_code == 200
        rows = r.json()
        assert len(rows) == 5
        assert rows[0]["timestamp"] < rows[-1]["timestamp"]   # chronological


def test_laps_endpoint_aggregates(tmp_path):
    app = _make_app(tmp_path)
    store = app.state.store
    for lap in (1, 2):
        for i in range(11):
            store.append_sample(TelemetrySample(
                session_id="test",
                timestamp=float(lap * 100 + i),     # globally unique
                speed=30.0, rpm=8000.0, gear=3, throttle=1.0, brake=0.0,
                distance=float(i * 100), lap=lap,
            ))
    with TestClient(app) as client:
        r = client.get("/sessions/test/laps")
        assert r.status_code == 200
        j = r.json()
        assert len(j["laps"]) == 2
        assert j["best"] is not None


def test_ws_telemetry_receives_broadcast(tmp_path):
    app = _make_app(tmp_path)
    with TestClient(app) as client:
        with client.websocket_connect("/ws/telemetry") as ws:
            # Drive a broadcast directly through the manager.
            asyncio.new_event_loop().run_until_complete(
                app.state.manager.broadcast(
                    "telemetry", {"speed": 99.0, "session_id": "test"},
                )
            )
            msg = ws.receive_json()
            assert msg["speed"] == 99.0
