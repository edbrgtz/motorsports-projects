"""CANPublisher — generator → virtual CAN frames (Stage 5A).

Takes a `TelemetrySample` async-iterator (the project's existing
synthetic generator or a CSV-replay one) and packs each sample into
the *real* DBC-defined CAN frames, writing them to a python-can bus.

The point: even with zero physical hardware on a laptop, you can run

    publisher(generator) → virtual:// bus → CANRouter → dashboard

— and you've exercised the same code path you'd use against a real
SocketCAN device. Stage-5A tests use exactly this setup.

Encoding is left to cantools: it knows the DBC's scale/offset/length,
and `Message.encode(...)` returns the exact bytes a real ECU would
emit (within the resolution allowed by the DBC).
"""

from __future__ import annotations
import asyncio
import logging
from dataclasses import dataclass
from typing import AsyncIterator, Optional

import can

from backend.telemetry.schema import TelemetrySample
from .dbc import load_dbc
from .source import open_bus

log = logging.getLogger(__name__)

# How each DBC message is filled from a TelemetrySample. Anything
# missing from the sample (None) is skipped for that one message.
SAMPLE_TO_MESSAGES: list[tuple[str, dict[str, str]]] = [
    ("ECU_PWRTRAIN_1", {
        "Speed_mps":  "speed",
        "RPM":        "rpm",
        "Gear":       "gear",
        "Distance_m": "distance",
    }),
    ("ECU_PWRTRAIN_2", {
        "Throttle": "throttle",
        "Brake":    "brake",
    }),
    ("IMU_DYNAMICS", {
        "LatAccel_g":  "lat_g",
        "LongAccel_g": "long_g",
    }),
    ("TIRE_TEMPS", {
        "TireTemp_FL_C": "tire_temp_fl",
        "TireTemp_FR_C": "tire_temp_fr",
        "TireTemp_RL_C": "tire_temp_rl",
        "TireTemp_RR_C": "tire_temp_rr",
    }),
    ("BMS_STATE", {
        "Battery_SoC":    "battery_soc",
        "Battery_Temp_C": "battery_temp",
    }),
    ("LAP_TIMING", {
        "Lap":          "lap",
        "LapTime_s":    "lap_time",
        "Timestamp_s":  "timestamp",
    }),
]


@dataclass
class PublisherStats:
    samples: int = 0
    frames: int = 0
    encode_errors: int = 0
    send_errors: int = 0


class CANPublisher:
    """Async task that publishes one set of frames per TelemetrySample."""

    def __init__(self,
                 *,
                 bus_spec: str,
                 dbc_path: Optional[str] = None,
                 stream: Optional[AsyncIterator[TelemetrySample]] = None):
        self.bus_spec = bus_spec
        self.db = load_dbc(dbc_path)
        self.stream = stream
        self.stats = PublisherStats()
        self._bus: Optional[can.BusABC] = None
        self._task: Optional[asyncio.Task] = None
        self._stop = asyncio.Event()
        # cache messages by name
        self._msgs = {m.name: m for m in self.db.messages}

    # ---- lifecycle ----
    async def start(self) -> None:
        if self.stream is None:
            raise RuntimeError("CANPublisher.start: no stream attached")
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._bus = open_bus(self.bus_spec)
        self._task = asyncio.create_task(self._run(), name="can-publisher")
        log.info("CANPublisher started bus=%s", self.bus_spec)

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):    # noqa: BLE001
                pass
        self._task = None
        if self._bus is not None:
            try:
                self._bus.shutdown()
            except Exception:                              # noqa: BLE001
                pass
            self._bus = None
        log.info("CANPublisher stopped samples=%d frames=%d",
                  self.stats.samples, self.stats.frames)

    # ---- main loop ----
    async def _run(self) -> None:
        assert self.stream is not None
        async for sample in self.stream:
            if self._stop.is_set():
                break
            self.publish_sample(sample)
            # Yield to the event loop so other tasks can run.
            await asyncio.sleep(0)

    # ---- per-sample encode + send ----
    def publish_sample(self, sample: TelemetrySample) -> int:
        """Encode one sample as several DBC frames and write them out.

        Returns the number of frames actually sent.
        """
        assert self._bus is not None, "publisher not started"
        sent = 0
        for msg_name, sig_to_field in SAMPLE_TO_MESSAGES:
            msg = self._msgs.get(msg_name)
            if msg is None:
                continue
            payload: dict[str, float] = {}
            for sig_name, field in sig_to_field.items():
                value = getattr(sample, field, None)
                if value is None:
                    payload = {}
                    break
                payload[sig_name] = _clip_to_signal(msg, sig_name, float(value))
            if not payload:
                continue
            try:
                data = msg.encode(payload, scaling=True, padding=True,
                                   strict=False)
            except Exception:                              # noqa: BLE001
                self.stats.encode_errors += 1
                continue
            frame = can.Message(
                arbitration_id=msg.frame_id, is_extended_id=False,
                data=data, timestamp=sample.timestamp,
            )
            try:
                self._bus.send(frame, timeout=0.5)
                sent += 1
            except can.CanError:
                self.stats.send_errors += 1
        self.stats.samples += 1
        self.stats.frames += sent
        return sent


def _clip_to_signal(msg, sig_name: str, value: float) -> float:
    """Clamp `value` into the signal's [min, max] range from the DBC."""
    for s in msg.signals:
        if s.name == sig_name:
            lo, hi = s.minimum, s.maximum
            if lo is not None and value < lo:
                return float(lo)
            if hi is not None and value > hi:
                return float(hi)
            return value
    return value
