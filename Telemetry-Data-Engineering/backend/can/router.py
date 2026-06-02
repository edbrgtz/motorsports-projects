"""CANRouter — async glue between python-can and the broadcaster (Stage 5A).

One long-running task per app:

    bus  →  decoder.SlotAggregator
                 │
                 ├──→ raw decoded frames    /ws/can subscribers
                 │
                 └──→ TelemetrySample @ Nhz  → broadcaster (telemetry, lap-delta, anomalies)

The router pulls from the bus through python-can's Notifier (which
hands frames to a Listener on a dedicated thread). We bridge that
thread back into asyncio via a queue, so the rest of the system stays
single-threaded async like Stages 2-4.

Snapshot rate is configurable. The CAN bus can deliver thousands of
frames per second; we only need a TelemetrySample at ~20-50 Hz to
drive the dashboard. Setting `snapshot_hz=0` disables snapshotting
entirely (use this when the router is *only* serving `/ws/can`).
"""

from __future__ import annotations
import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Optional

import can

from backend.telemetry.schema import TelemetrySample
from backend.websocket.manager import ConnectionManager
from backend.websocket.server import (
    CHANNEL_TELEMETRY, CHANNEL_LAP_DELTA, CHANNEL_ANOMALY,
    _sample_payload, _delta_payload,
)
from backend.database.repository import TelemetryRepository
from analytics.lap_analysis.lap_delta import LapDeltaCalculator
from analytics.anomaly_detection.detector import AnomalyDetector
from .dbc import SignalMapping, load_dbc, describe
from .decoder import SlotAggregator
from .source import open_bus

log = logging.getLogger(__name__)

CHANNEL_CAN = "can"


@dataclass
class CANRouterStatus:
    running: bool
    bus_spec: str
    session_id: str
    snapshot_hz: float
    samples_emitted: int
    frames_in: int
    last_sample_ts: Optional[float] = None


class _AsyncQueueListener(can.Listener):
    """python-can Listener that pushes frames onto an asyncio.Queue.

    The Notifier calls `on_message_received` from a background thread,
    so we bounce through `loop.call_soon_threadsafe`.
    """

    def __init__(self, loop: asyncio.AbstractEventLoop,
                 queue: asyncio.Queue):
        self.loop = loop
        self.queue = queue

    def on_message_received(self, msg: can.Message) -> None:
        try:
            self.loop.call_soon_threadsafe(self.queue.put_nowait, msg)
        except RuntimeError:
            # loop closed during shutdown
            pass


class CANRouter:
    """Bridge a python-can bus into the rest of the system."""

    def __init__(self,
                 *,
                 bus_spec: str,
                 manager: ConnectionManager,
                 store: TelemetryRepository,
                 dbc_path: Optional[str] = None,
                 mapping: Optional[SignalMapping] = None,
                 session_id: str = "can-live",
                 snapshot_hz: float = 20.0,
                 persist: bool = True,
                 broadcast_raw: bool = True):
        self.bus_spec = bus_spec
        self.manager = manager
        self.store = store
        self.session_id = session_id
        self.snapshot_hz = snapshot_hz
        self.persist = persist
        self.broadcast_raw = broadcast_raw

        self.db = load_dbc(dbc_path)
        self.mapping = mapping or SignalMapping.default()
        self.agg = SlotAggregator(self.db, self.mapping,
                                   session_id=session_id)
        self.lap_delta = LapDeltaCalculator()
        self.anomaly = AnomalyDetector()

        self._bus: Optional[can.BusABC] = None
        self._notifier: Optional[can.Notifier] = None
        self._queue: Optional[asyncio.Queue] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._snapshot_task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        self._samples_emitted = 0
        self._last_sample_ts: Optional[float] = None

    # ---- lifecycle ----
    async def start(self) -> None:
        if self._reader_task is not None and not self._reader_task.done():
            return
        self._stop.clear()
        loop = asyncio.get_running_loop()
        self._queue = asyncio.Queue(maxsize=10_000)
        self._bus = open_bus(self.bus_spec)
        self._notifier = can.Notifier(
            self._bus,
            [_AsyncQueueListener(loop, self._queue)],
            timeout=0.1,
        )
        self._reader_task = asyncio.create_task(self._reader_loop(),
                                                 name="can-reader")
        if self.snapshot_hz > 0:
            self._snapshot_task = asyncio.create_task(self._snapshot_loop(),
                                                       name="can-snapshot")
        log.info("CANRouter started spec=%s session=%s snapshot=%.1fHz",
                  self.bus_spec, self.session_id, self.snapshot_hz)

    async def stop(self) -> None:
        self._stop.set()
        for t in (self._reader_task, self._snapshot_task):
            if t is not None:
                t.cancel()
        for t in (self._reader_task, self._snapshot_task):
            if t is not None:
                try:
                    await t
                except (asyncio.CancelledError, Exception):    # noqa: BLE001
                    pass
        self._reader_task = None
        self._snapshot_task = None
        if self._notifier is not None:
            try:
                self._notifier.stop(timeout=0.5)
            except Exception:                                  # noqa: BLE001
                pass
            self._notifier = None
        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:                                  # noqa: BLE001
                pass
            self._bus = None
        log.info("CANRouter stopped frames=%d samples=%d",
                  self.agg.stats.frames_in, self._samples_emitted)

    # ---- loops ----
    async def _reader_loop(self) -> None:
        assert self._queue is not None
        while not self._stop.is_set():
            try:
                msg = await asyncio.wait_for(self._queue.get(), timeout=0.5)
            except asyncio.TimeoutError:
                continue
            pairs = self.agg.ingest(msg)
            if self.broadcast_raw and pairs:
                payload = {
                    "frame_id": msg.arbitration_id,
                    "frame_id_hex": f"0x{msg.arbitration_id:03X}",
                    "ts": msg.timestamp,
                    "dlc": msg.dlc,
                    "data_hex": msg.data.hex(),
                    "signals": {n: v for n, v in pairs},
                }
                await self.manager.broadcast(CHANNEL_CAN, payload)

    async def _snapshot_loop(self) -> None:
        dt = 1.0 / max(self.snapshot_hz, 1e-3)
        while not self._stop.is_set():
            await asyncio.sleep(dt)
            sample = self.agg.snapshot()
            if sample is None:
                continue
            await self._emit(sample)

    async def _emit(self, sample: TelemetrySample) -> None:
        if self.persist:
            try:
                self.store.append_sample(sample)
            except Exception:                                  # noqa: BLE001
                log.exception("CAN sample persist failed")
        delta = self.lap_delta.update(sample)
        anomalies = self.anomaly.check(sample)
        tasks = [
            self.manager.broadcast(CHANNEL_TELEMETRY, _sample_payload(sample)),
            self.manager.broadcast(CHANNEL_LAP_DELTA, _delta_payload(delta)),
        ]
        for a in anomalies:
            tasks.append(self.manager.broadcast(CHANNEL_ANOMALY, a.to_dict()))
        await asyncio.gather(*tasks)
        self._samples_emitted += 1
        self._last_sample_ts = sample.timestamp

    # ---- introspection ----
    def status(self) -> CANRouterStatus:
        return CANRouterStatus(
            running=(self._reader_task is not None
                      and not self._reader_task.done()),
            bus_spec=self.bus_spec,
            session_id=self.session_id,
            snapshot_hz=self.snapshot_hz,
            samples_emitted=self._samples_emitted,
            frames_in=self.agg.stats.frames_in,
            last_sample_ts=self._last_sample_ts,
        )

    def describe_bus(self) -> dict[str, Any]:
        return {
            "bus_spec": self.bus_spec,
            "session_id": self.session_id,
            "snapshot_hz": self.snapshot_hz,
            "messages": describe(self.db),
            "stats": self.agg.stats.as_dict(),
        }
