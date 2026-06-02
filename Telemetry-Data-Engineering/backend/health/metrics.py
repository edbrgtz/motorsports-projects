"""Health metrics collector (Stage 5C).

Builds a `HealthSnapshot` once per tick by pulling from:

  - psutil:    CPU %, memory %, RSS, thread count (the OS-level view)
  - subprocess + nvidia-smi: GPU temp on hosts that have a CUDA card
  - broadcaster: samples_streamed, last_sample_age, sliding stream Hz
  - ConnectionManager: subscriber counts per WS channel
  - CAN router (optional): frame counters + decode-error rate
  - external (camera, sensors): injected via `set_external_metrics(...)`

For Formula Student Driverless the camera + sensor inputs come from
the autonomy stack — there's no built-in way to measure them. We
expose `inject(...)` so an integrator can push the latest camera
latency + sensor failure count from outside, then the rule engine
applies the thresholds the brief describes.
"""

from __future__ import annotations
import logging
import os
import shutil
import subprocess
import time
from collections import deque
from typing import Any, Optional

import psutil

from backend.database.repository import TelemetryRepository
from backend.websocket.manager import ConnectionManager
from backend.websocket.server import (
    CHANNEL_ANOMALY, CHANNEL_LAP_DELTA, CHANNEL_TELEMETRY,
    TelemetryBroadcaster,
)
from backend.can.router import CHANNEL_CAN
from .schema import HealthSnapshot

log = logging.getLogger(__name__)


CHANNEL_ALERTS = "alerts"
CHANNEL_HEALTH = "health"


class HealthMetrics:
    """Periodic collector. Call `snapshot()` to get the latest values."""

    def __init__(self,
                 broadcaster: TelemetryBroadcaster,
                 manager: ConnectionManager,
                 store: TelemetryRepository,
                 *,
                 hz_window: int = 50,
                 process: Optional[psutil.Process] = None,
                 gpu_probe_every_s: float = 5.0,
                 nvidia_smi_path: Optional[str] = None,
                 ) -> None:
        self.broadcaster = broadcaster
        self.manager = manager
        self.store = store
        self.hz_window = hz_window
        self.process = process or psutil.Process(os.getpid())
        self.gpu_probe_every_s = gpu_probe_every_s
        self.nvidia_smi_path = nvidia_smi_path or shutil.which("nvidia-smi")

        self._sample_ts_window: deque[float] = deque(maxlen=hz_window)
        self._last_sample_count = 0
        self._start = time.time()

        # External injections (Driverless camera, sensor fail count, …)
        self._external: dict[str, Any] = {}

        # GPU temp cache so we don't shell out on every tick
        self._gpu_last_t = 0.0
        self._gpu_last_value: Optional[float] = None

    # ---- external injection ----
    def inject(self, **kwargs: Any) -> None:
        """Push external metrics into the next snapshot.

        Accepted keys:
          camera_latency_ms, dropped_packets, sensor_failures,
          db_write_latency_ms
        """
        for k, v in kwargs.items():
            if v is None:
                self._external.pop(k, None)
            else:
                self._external[k] = v

    # ---- snapshot ----
    def snapshot(self) -> HealthSnapshot:
        now = time.time()
        snap = HealthSnapshot(timestamp=now)

        # ---- psutil (process + system) ----
        try:
            snap.cpu_pct = float(self.process.cpu_percent(interval=None))
            mem = self.process.memory_info()
            snap.process_rss_mb = float(mem.rss) / (1024 * 1024)
            snap.memory_pct = float(psutil.virtual_memory().percent)
            snap.thread_count = int(self.process.num_threads())
        except (psutil.NoSuchProcess, psutil.AccessDenied):    # pragma: no cover
            pass

        # ---- GPU temp ----
        snap.gpu_temp_c = self._gpu_temp(now)

        # ---- WebSocket subscribers ----
        snap.ws_telemetry_clients = self.manager.subscriber_count(CHANNEL_TELEMETRY)
        snap.ws_can_clients = self.manager.subscriber_count(CHANNEL_CAN)
        snap.ws_alerts_clients = self.manager.subscriber_count(CHANNEL_ALERTS)

        # ---- broadcaster ----
        try:
            samples = int(self.broadcaster.sample_count)
            last = self.broadcaster.last_sample
            if samples > self._last_sample_count:
                self._sample_ts_window.append(now)
            snap.samples_streamed = samples
            if last is not None:
                # Use wall-clock; sample.timestamp is bus-relative
                snap.last_sample_age_s = max(
                    0.0, now - self._sample_ts_window[-1]
                ) if self._sample_ts_window else None
            if len(self._sample_ts_window) >= 2:
                window_span = self._sample_ts_window[-1] - self._sample_ts_window[0]
                if window_span > 0:
                    snap.stream_hz = (len(self._sample_ts_window) - 1) / window_span
            self._last_sample_count = samples
        except Exception:                                  # noqa: BLE001
            log.exception("broadcaster metrics fetch failed")

        # ---- CAN (optional) ----
        try:
            from backend.can.router import CANRouter        # late import
            # Pull the router off the app state if it exists
            can = getattr(self.broadcaster, "_can_router", None)
        except ImportError:
            can = None
        # Most-installations carry the CAN router on app.state — we
        # accept either path. The supervisor wires the live router in.
        if hasattr(self, "_can_router") and self._can_router is not None:
            stats = self._can_router.agg.stats
            snap.can_frames_in = stats.frames_in
            snap.can_frames_decoded = stats.frames_decoded
            snap.can_decode_errors = stats.frames_decode_error
            snap.can_unknown_id = stats.frames_unknown_id

        # ---- external injections ----
        for k, v in self._external.items():
            if hasattr(snap, k):
                setattr(snap, k, v)

        snap.uptime_s = now - self._start
        return snap

    def attach_can(self, can_router) -> None:
        """Optional wiring once the CAN router is up."""
        self._can_router = can_router

    # ---- GPU temp probing ----
    def _gpu_temp(self, now: float) -> Optional[float]:
        if not self.nvidia_smi_path:
            return None
        if now - self._gpu_last_t < self.gpu_probe_every_s:
            return self._gpu_last_value
        self._gpu_last_t = now
        try:
            out = subprocess.run(
                [self.nvidia_smi_path,
                 "--query-gpu=temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=2.0,
            )
            if out.returncode != 0:
                self._gpu_last_value = None
                return None
            line = (out.stdout or "").strip().splitlines()[0]
            self._gpu_last_value = float(line)
        except Exception:                                      # noqa: BLE001
            self._gpu_last_value = None
        return self._gpu_last_value
