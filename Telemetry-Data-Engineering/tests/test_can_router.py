"""Tests for backend.can.router — async end-to-end on a virtual bus."""

from __future__ import annotations
import asyncio
import time
from pathlib import Path

import can
import pytest

from backend.api.app import create_app
from backend.can.publisher import CANPublisher
from backend.can.router import CANRouter
from backend.database.sqlite_store import SqliteStore
from backend.telemetry.schema import SessionInfo, TelemetrySample
from backend.websocket.manager import ConnectionManager


def _sample(t: float, **kw) -> TelemetrySample:
    base = dict(session_id="x", timestamp=t,
                speed=50.0, rpm=8000.0, gear=4,
                throttle=0.8, brake=0.0, distance=t * 50.0, lap=1)
    base.update(kw)
    return TelemetrySample(**base)


@pytest.mark.asyncio
async def test_router_decodes_published_frames_into_samples(tmp_path: Path):
    """Publisher → virtual bus → router → broadcaster.last_sample."""
    spec = "virtual://router-test"
    store = SqliteStore(tmp_path / "r.db")
    store.upsert_session(SessionInfo(session_id="test"))
    mgr = ConnectionManager()
    router = CANRouter(
        bus_spec=spec, manager=mgr, store=store,
        session_id="test", snapshot_hz=50.0, persist=True,
    )
    publisher = CANPublisher(bus_spec=spec)

    await router.start()
    publisher._bus = router._bus.__class__(channel="router-test", interface="virtual")
    try:
        # Publish ten different samples
        for i in range(10):
            publisher.publish_sample(_sample(t=0.05 * i, distance=i * 5.0))
            await asyncio.sleep(0.02)
        # Give the router a beat to drain the queue + emit a snapshot.
        await asyncio.sleep(0.5)

        status = router.status()
        assert status.frames_in >= 6        # at least one full sample's worth
        assert status.samples_emitted >= 1
        assert store.sample_count("test") >= 1
    finally:
        publisher._bus.shutdown()
        await router.stop()


@pytest.mark.asyncio
async def test_router_status_when_idle(tmp_path: Path):
    spec = "virtual://idle-test"
    store = SqliteStore(tmp_path / "i.db")
    mgr = ConnectionManager()
    router = CANRouter(
        bus_spec=spec, manager=mgr, store=store,
        session_id="idle", snapshot_hz=10.0, persist=False,
    )
    s = router.status()
    assert s.running is False
    assert s.frames_in == 0
    assert s.samples_emitted == 0


def test_app_without_can_returns_503_on_can_endpoints(tmp_path: Path, monkeypatch):
    """No CAN_BUS_SPEC env var → CAN feature disabled, /can/status returns 503."""
    monkeypatch.delenv("CAN_BUS_SPEC", raising=False)
    app = create_app(db_path=tmp_path / "noc.db", session_id="t",
                      hz=10.0, csv_path=None, duration_s=1.0, autostart=False)
    from fastapi.testclient import TestClient
    with TestClient(app) as c:
        r = c.get("/can/status")
        assert r.status_code == 503
        r = c.get("/can/dbc")
        assert r.status_code == 503
