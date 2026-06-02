"""Tests for the ConnectionManager fan-out logic."""

from __future__ import annotations
import asyncio
import pytest

from backend.websocket.manager import ConnectionManager


class FakeWS:
    """Minimal duck-type stand-in for fastapi.WebSocket."""
    def __init__(self, fail_on_send: bool = False) -> None:
        self.received: list = []
        self.accepted = False
        self.fail_on_send = fail_on_send

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, payload) -> None:
        if self.fail_on_send:
            raise RuntimeError("simulated dead socket")
        self.received.append(payload)


@pytest.mark.asyncio
async def test_broadcast_fans_out_to_all_subscribers():
    mgr = ConnectionManager()
    a, b, c = FakeWS(), FakeWS(), FakeWS()
    await mgr.connect(a, "telemetry")
    await mgr.connect(b, "telemetry")
    await mgr.connect(c, "other")
    await mgr.broadcast("telemetry", {"speed": 100})
    assert a.received == [{"speed": 100}]
    assert b.received == [{"speed": 100}]
    assert c.received == []         # different channel


@pytest.mark.asyncio
async def test_broadcast_evicts_dead_clients():
    mgr = ConnectionManager()
    alive = FakeWS()
    dead = FakeWS(fail_on_send=True)
    await mgr.connect(alive, "telemetry")
    await mgr.connect(dead, "telemetry")
    assert mgr.subscriber_count("telemetry") == 2
    await mgr.broadcast("telemetry", {"x": 1})
    assert alive.received == [{"x": 1}]
    assert mgr.subscriber_count("telemetry") == 1   # dead one evicted


@pytest.mark.asyncio
async def test_disconnect_removes_subscriber():
    mgr = ConnectionManager()
    a = FakeWS()
    await mgr.connect(a, "telemetry")
    await mgr.disconnect(a, "telemetry")
    assert mgr.subscriber_count("telemetry") == 0
    await mgr.broadcast("telemetry", {"x": 1})       # no error
    assert a.received == []


@pytest.mark.asyncio
async def test_broadcast_with_no_subscribers_is_noop():
    mgr = ConnectionManager()
    await mgr.broadcast("telemetry", {"x": 1})       # must not raise
