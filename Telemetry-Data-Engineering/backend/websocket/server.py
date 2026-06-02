"""Live telemetry broadcaster + WebSocket endpoints (Stage 2).

This is the heart of Stage 2:

    generator → broadcaster → SQLite store
                           → ConnectionManager → /ws/telemetry subscribers
                           → LapDeltaCalculator → /ws/lap-delta subscribers

The broadcaster runs as a single background task per-app. It pulls from
the configured TelemetrySample async-generator (see backend.telemetry.generator)
at whatever rate the generator dictates, persists each sample, runs the
incremental lap-delta calculator, and pushes both payloads to subscribed
WebSocket clients.

The broadcaster auto-restarts if the underlying stream completes — useful
when replaying a finite CSV: when the file ends we restart from the top,
so the dashboard keeps moving for as long as someone is watching.
"""

from __future__ import annotations
import asyncio
import logging
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from ..telemetry.generator import build_stream
from ..telemetry.schema import TelemetrySample
from ..database.sqlite_store import SqliteStore
from analytics.lap_analysis.lap_delta import LapDeltaCalculator, LapDeltaResult
from analytics.anomaly_detection.detector import AnomalyDetector, Anomaly
from .manager import ConnectionManager

log = logging.getLogger(__name__)

CHANNEL_TELEMETRY = "telemetry"
CHANNEL_LAP_DELTA = "lap-delta"
CHANNEL_ANOMALY   = "anomalies"
ANOMALY_HISTORY_LIMIT = 200


class TelemetryBroadcaster:
    """Owns the producer task that publishes samples to all subscribers."""

    def __init__(self,
                 store: SqliteStore,
                 manager: ConnectionManager,
                 *,
                 csv_path: Optional[Path | str] = None,
                 session_id: str = "live",
                 hz: float = 20.0,
                 loop_laps: int = 5,
                 duration_s: float = 60.0):
        self.store = store
        self.manager = manager
        self.csv_path = csv_path
        self.session_id = session_id
        self.hz = hz
        self.loop_laps = loop_laps
        self.duration_s = duration_s
        self.lap_delta = LapDeltaCalculator()
        self.anomaly = AnomalyDetector()
        self._task: Optional[asyncio.Task[None]] = None
        self._stop = asyncio.Event()
        self._sample_count = 0
        self._last_sample: Optional[TelemetrySample] = None
        self._last_delta: Optional[LapDeltaResult] = None
        self._recent_anomalies: list[Anomaly] = []

    # ---- lifecycle ----
    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(), name="telemetry-broadcaster")
        log.info("broadcaster started session=%s hz=%.1f", self.session_id, self.hz)

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._task = None
        log.info("broadcaster stopped session=%s samples=%d",
                 self.session_id, self._sample_count)

    # ---- introspection ----
    @property
    def sample_count(self) -> int:
        return self._sample_count

    @property
    def last_sample(self) -> Optional[TelemetrySample]:
        return self._last_sample

    @property
    def last_delta(self) -> Optional[LapDeltaResult]:
        return self._last_delta

    @property
    def recent_anomalies(self) -> list[Anomaly]:
        """Most-recent N anomalies seen this run (newest last)."""
        return list(self._recent_anomalies)

    # ---- replay mode ----
    async def replay_samples(self,
                              samples: list[TelemetrySample],
                              *,
                              pace: float = 1.0,
                              restart_synthetic_after: bool = True,
                              ) -> dict:
        """Pause the synthetic generator and play `samples` through the
        full broadcast path (persist + analytics + WebSocket fan-out) at
        their original wall-clock timing.

        Args:
          pace: 1.0 = real time. 2.0 = double speed. 0.5 = slow-motion.
          restart_synthetic_after: when the replay ends, resume the
            synthetic generator (default True).

        Returns a dict with playback stats so the REST handler can
        return something useful synchronously.
        """
        if not samples:
            return {"played": 0, "duration_s": 0.0, "pace": pace}
        # 1. stop synthetic stream if it's running. We don't care about
        #    the prior was_running state for the resume decision below —
        #    the *caller's* `restart_synthetic_after` is authoritative.
        if self._task is not None and not self._task.done():
            await self.stop()
        # 2. play through
        samples = sorted(samples, key=lambda s: s.timestamp)
        played = 0
        start_wall = asyncio.get_event_loop().time()
        t0 = samples[0].timestamp
        for s in samples:
            target = (s.timestamp - t0) / max(pace, 1e-3)
            now = asyncio.get_event_loop().time() - start_wall
            wait = target - now
            if wait > 0:
                await asyncio.sleep(wait)
            await self._handle(s)
            played += 1
        duration = asyncio.get_event_loop().time() - start_wall
        # 3. resume synthetic stream — driven by the caller's intent,
        #    not by what was running before. This avoids the bug where
        #    a *sequence* of replays (each turning off `restart`
        #    until the last) leaves the broadcaster permanently
        #    stopped because was_running became False on replay #2.
        if restart_synthetic_after and (
            self._task is None or self._task.done()
        ):
            self.lap_delta = LapDeltaCalculator()  # fresh reference lap
            self.anomaly = AnomalyDetector()
            await self.start()
        return {"played": played, "duration_s": round(duration, 2),
                "pace": pace}

    # ---- main loop ----
    async def _run(self) -> None:
        """Pull from the generator forever. Restart on EOF."""
        while not self._stop.is_set():
            stream = build_stream(
                csv_path=self.csv_path,
                session_id=self.session_id,
                hz=self.hz,
                loop_laps=self.loop_laps,
                duration_s=self.duration_s,
            )
            try:
                async for sample in stream:
                    if self._stop.is_set():
                        break
                    await self._handle(sample)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("broadcaster stream failed; restarting in 1s")
                await asyncio.sleep(1.0)
            else:
                # Natural EOF — pause a beat, then restart so the dashboard
                # keeps moving when replaying a finite CSV.
                log.info("stream ended; restarting in 1s")
                await asyncio.sleep(1.0)

    async def _handle(self, sample: TelemetrySample) -> None:
        # 1. persist
        try:
            self.store.append_sample(sample)
        except Exception:  # noqa: BLE001
            log.exception("sqlite append failed")

        # 2. live lap-delta + anomaly checks
        result = self.lap_delta.update(sample)
        anomalies = self.anomaly.check(sample)
        if anomalies:
            self._recent_anomalies.extend(anomalies)
            if len(self._recent_anomalies) > ANOMALY_HISTORY_LIMIT:
                self._recent_anomalies = self._recent_anomalies[-ANOMALY_HISTORY_LIMIT:]

        # 3. fan out
        broadcasts = [
            self.manager.broadcast(CHANNEL_TELEMETRY, _sample_payload(sample)),
            self.manager.broadcast(CHANNEL_LAP_DELTA, _delta_payload(result)),
        ]
        for a in anomalies:
            broadcasts.append(self.manager.broadcast(CHANNEL_ANOMALY, a.to_dict()))
        await asyncio.gather(*broadcasts)

        self._sample_count += 1
        self._last_sample = sample
        self._last_delta = result


# ---------- payload shaping ----------

def _sample_payload(sample: TelemetrySample) -> dict[str, Any]:
    """Wire format for /ws/telemetry. Includes derived speed_kmh so the
    dashboard doesn't have to compute it."""
    d = sample.model_dump(exclude_none=False)
    d["speed_kmh"] = sample.speed_kmh
    return d


def _delta_payload(result: LapDeltaResult) -> dict[str, Any]:
    return {
        "timestamp": result.timestamp,
        "lap": result.lap,
        "distance": result.distance,
        "lap_elapsed": result.lap_elapsed,
        "delta": result.delta,
        "reference_lap": result.reference_lap,
        "reference_lap_time": result.reference_lap_time,
        "lap_completed": result.lap_completed,
        "completed_lap_time": result.completed_lap_time,
        "new_best": result.new_best,
    }


# ---------- WebSocket router ----------

def build_router(manager: ConnectionManager,
                 broadcaster: TelemetryBroadcaster) -> APIRouter:
    """Build the /ws router. Caller wires the broadcaster + manager."""
    router = APIRouter()

    @router.websocket("/ws/telemetry")
    async def ws_telemetry(websocket: WebSocket) -> None:
        await manager.connect(websocket, CHANNEL_TELEMETRY)
        try:
            # Replay the latest known sample immediately so a freshly-
            # connected client doesn't stare at an empty chart for up to
            # 1/hz seconds.
            if broadcaster.last_sample is not None:
                await websocket.send_json(_sample_payload(broadcaster.last_sample))
            # We don't expect inbound messages but we need to await *something*
            # so the connection stays open. receive_text raises on disconnect.
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket, CHANNEL_TELEMETRY)

    @router.websocket("/ws/lap-delta")
    async def ws_lap_delta(websocket: WebSocket) -> None:
        await manager.connect(websocket, CHANNEL_LAP_DELTA)
        try:
            if broadcaster.last_delta is not None:
                await websocket.send_json(_delta_payload(broadcaster.last_delta))
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket, CHANNEL_LAP_DELTA)

    @router.websocket("/ws/anomalies")
    async def ws_anomalies(websocket: WebSocket) -> None:
        await manager.connect(websocket, CHANNEL_ANOMALY)
        try:
            # Replay recent history so a freshly-connected client sees
            # what fired before it joined.
            for a in broadcaster.recent_anomalies[-20:]:
                await websocket.send_json(a.to_dict())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket, CHANNEL_ANOMALY)

    return router
