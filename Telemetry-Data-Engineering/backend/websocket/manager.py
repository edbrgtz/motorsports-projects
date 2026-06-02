"""WebSocket connection manager (Stage 2).

A tiny, framework-agnostic fan-out: clients register, the broadcaster
publishes a payload, and every connected client gets it. Slow / dead
clients are evicted instead of blocking the whole stream — telemetry
must not stall because one tab fell behind.

Two channels live in parallel:
    - "telemetry"  → raw TelemetrySample JSON
    - "lap-delta"  → LapDeltaResult JSON

Each channel has its own registry, so a client can subscribe to just
what it needs.
"""

from __future__ import annotations
import asyncio
import logging
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

log = logging.getLogger(__name__)


class ConnectionManager:
    """In-process pub/sub over WebSocket connections."""

    def __init__(self) -> None:
        self._channels: dict[str, set[WebSocket]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket, channel: str) -> None:
        await ws.accept()
        async with self._lock:
            self._channels[channel].add(ws)
        log.info("ws connected channel=%s (n=%d)",
                 channel, len(self._channels[channel]))

    async def disconnect(self, ws: WebSocket, channel: str) -> None:
        async with self._lock:
            self._channels[channel].discard(ws)
        log.info("ws disconnected channel=%s (n=%d)",
                 channel, len(self._channels[channel]))

    def subscriber_count(self, channel: str) -> int:
        return len(self._channels.get(channel, ()))

    async def broadcast(self, channel: str, payload: Any) -> None:
        """Send `payload` (auto-JSON-encoded) to all subscribers on a channel.

        Dead clients are removed silently. We snapshot the registry before
        iterating so a concurrent connect/disconnect doesn't mutate it
        mid-send.
        """
        async with self._lock:
            targets = list(self._channels.get(channel, ()))
        if not targets:
            return
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception as exc:  # noqa: BLE001
                log.debug("ws dropped (%s) on channel=%s", exc, channel)
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self._channels[channel].discard(ws)
