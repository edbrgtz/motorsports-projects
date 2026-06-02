"""CAN frame decode + slot-fill aggregation (Stage 5A).

Real automotive buses spread one logical telemetry "snapshot" across
several messages, each emitted on its own schedule:

    0x100  ECU_PWRTRAIN_1     100 Hz   speed/RPM/gear/distance
    0x101  ECU_PWRTRAIN_2     100 Hz   throttle/brake
    0x110  IMU_DYNAMICS       50  Hz   lat_g/long_g
    0x200  TIRE_TEMPS          5  Hz   four corner temps
    0x300  BMS_STATE           5  Hz   SoC + pack temp
    0x400  LAP_TIMING          1  Hz   lap counter + last lap time

The Stage-2 broadcaster expects a single `TelemetrySample` at a time.
We bridge the two worlds with a **slot aggregator**: every decoded
signal lands into a slot keyed by the destination field name, and the
caller asks for a `snapshot()` at whatever rate it wants (typically
the slowest mandatory-message rate, e.g. 20-50 Hz). Slots persist
across snapshots — the last seen value wins until it's overwritten —
which exactly mirrors how a race-engineering display behaves.
"""

from __future__ import annotations
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from cantools.database.can.database import Database as CanDatabase
from can import Message as CanMessage

from backend.telemetry.schema import TelemetrySample
from .dbc import SignalMapping, message_index

log = logging.getLogger(__name__)


@dataclass
class DecodeStats:
    frames_in: int = 0
    frames_decoded: int = 0
    frames_unknown_id: int = 0
    frames_decode_error: int = 0
    per_id_counts: dict[int, int] = field(default_factory=dict)
    last_signal_value: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "frames_in": self.frames_in,
            "frames_decoded": self.frames_decoded,
            "frames_unknown_id": self.frames_unknown_id,
            "frames_decode_error": self.frames_decode_error,
            "per_id_counts": {
                f"0x{fid:03X}": n for fid, n in sorted(self.per_id_counts.items())
            },
            "last_signal_value": dict(self.last_signal_value),
        }


class SlotAggregator:
    """Folds incoming CAN frames into a rolling TelemetrySample.

    Methods:
        ingest(frame)  → list of decoded (name, value) pairs
        snapshot()     → TelemetrySample built from the current slots
                          (None if no required field has ever arrived)
    """

    # Required by the schema; we won't emit a snapshot until each of
    # these has been seen at least once.
    REQUIRED_FIELDS = ("speed", "rpm", "gear", "throttle", "brake")

    def __init__(self, db: CanDatabase, mapping: SignalMapping,
                 *, session_id: str = "can"):
        self.db = db
        self.msgs = message_index(db)
        self.mapping = mapping
        self.session_id = session_id
        self.slots: dict[str, Any] = {}
        self.stats = DecodeStats()
        self._t0_wall: Optional[float] = None       # wall clock at first sample
        self._t0_bus: Optional[float] = None        # bus timestamp at first

    # ---- decode ----
    def ingest(self, frame: CanMessage) -> list[tuple[str, Any]]:
        """Decode `frame`, fold any mapped signals into slots.

        Returns the list of (signal_name, value) pairs that were
        recognised — useful for the `/ws/can` live feed.
        """
        self.stats.frames_in += 1
        self.stats.per_id_counts[frame.arbitration_id] = (
            self.stats.per_id_counts.get(frame.arbitration_id, 0) + 1
        )
        m = self.msgs.get(frame.arbitration_id)
        if m is None:
            self.stats.frames_unknown_id += 1
            return []
        try:
            decoded = m.decode(bytes(frame.data), decode_choices=False,
                                allow_truncated=True)
        except Exception as exc:                       # noqa: BLE001
            self.stats.frames_decode_error += 1
            log.debug("decode failed for 0x%X: %s", frame.arbitration_id, exc)
            return []
        self.stats.frames_decoded += 1

        out: list[tuple[str, Any]] = []
        for sig_name, raw_value in decoded.items():
            value = _python_value(raw_value)
            self.stats.last_signal_value[sig_name] = value
            field_name = self.mapping.field_for(sig_name)
            if field_name is not None:
                self.slots[field_name] = value
            out.append((sig_name, value))

        # Track timestamps: prefer the bus-supplied one (cleaner) and
        # establish wall-clock <-> bus zero on the very first frame.
        if frame.timestamp:
            if self._t0_bus is None:
                self._t0_bus = float(frame.timestamp)
                self._t0_wall = time.time()
            self.slots["timestamp"] = float(frame.timestamp) - self._t0_bus
        return out

    # ---- snapshot ----
    def snapshot(self) -> Optional[TelemetrySample]:
        """Materialise a TelemetrySample from the current slots.

        Returns None until every REQUIRED_FIELD has been populated at
        least once — partial snapshots aren't useful for the analyser.
        """
        if not all(k in self.slots for k in self.REQUIRED_FIELDS):
            return None
        data = dict(self.slots)
        data.setdefault("session_id", self.session_id)
        data.setdefault("timestamp", 0.0)
        # Pydantic rejects unrecognised fields if `model_config` says
        # extra="forbid"; our schema is the default permissive one but
        # we still drop bogus keys defensively.
        allowed = set(TelemetrySample.model_fields.keys())
        clean = {k: v for k, v in data.items() if k in allowed}
        return TelemetrySample(**clean)


# ---------- helpers ----------

def _python_value(v: Any) -> Any:
    """Convert cantools NamedSignalValue / Decimal into a JSON-safe scalar."""
    # cantools may return a NamedSignalValue for enum signals. We want
    # the numeric form for downstream code.
    n = getattr(v, "value", None)
    if isinstance(n, (int, float)):
        return float(n) if isinstance(n, float) else int(n)
    if hasattr(v, "__int__") and not isinstance(v, (int, float, bool)):
        try:
            return float(v)
        except Exception:                              # noqa: BLE001
            pass
    return v
