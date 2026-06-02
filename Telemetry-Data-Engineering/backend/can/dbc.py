"""DBC loading + signal-to-channel mapping (Stage 5A).

A DBC file describes the wire format of a CAN bus: which signals live
inside which message ID, how they're scaled, what units they're in.
We use cantools for the parsing + decoding heavy-lifting and define a
small `SignalMapping` table that connects decoded signal names back to
`TelemetrySample` fields so the rest of the system (broadcaster,
analytics, dashboards) doesn't have to learn DBC at all.

The default mapping ships with the bundled `dbc/telemetry.dbc` —
swap either of them out via `load_dbc(path)` / `SignalMapping(...)` to
plug into another team's bus.
"""

from __future__ import annotations
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Optional, Union

import cantools
from cantools.database.can.database import Database as CanDatabase

log = logging.getLogger(__name__)

# Bundled DBC — covers every channel in TelemetrySample.
DEFAULT_DBC_PATH = Path(__file__).resolve().parent / "dbc" / "telemetry.dbc"


@dataclass(frozen=True)
class SignalMapping:
    """Glue between decoded CAN signals and TelemetrySample fields.

    For each entry, when the named signal is decoded out of a CAN
    frame, its value (already scaled by cantools) is stored in
    `sample[field]`. A small set of converters handle the units that
    don't match the schema 1:1 (e.g. SoC arrives as a ratio in [0,1]
    on the bus and goes straight in; lat_g/long_g are already in g).
    """
    pairs: dict[str, str] = field(default_factory=dict)

    @classmethod
    def default(cls) -> "SignalMapping":
        return cls(pairs={
            # ECU_PWRTRAIN_1 (0x100)
            "Speed_mps":      "speed",
            "RPM":            "rpm",
            "Gear":           "gear",
            "Distance_m":     "distance",
            # ECU_PWRTRAIN_2 (0x101)
            "Throttle":       "throttle",
            "Brake":          "brake",
            # IMU_DYNAMICS (0x110)
            "LatAccel_g":     "lat_g",
            "LongAccel_g":    "long_g",
            # TIRE_TEMPS (0x200)
            "TireTemp_FL_C":  "tire_temp_fl",
            "TireTemp_FR_C":  "tire_temp_fr",
            "TireTemp_RL_C":  "tire_temp_rl",
            "TireTemp_RR_C":  "tire_temp_rr",
            # BMS_STATE (0x300)
            "Battery_SoC":    "battery_soc",
            "Battery_Temp_C": "battery_temp",
            # LAP_TIMING (0x400)
            "Lap":            "lap",
            "LapTime_s":      "lap_time",
            "Timestamp_s":    "timestamp",
        })

    def field_for(self, signal_name: str) -> Optional[str]:
        return self.pairs.get(signal_name)


def load_dbc(path: Union[str, Path, None] = None) -> CanDatabase:
    """Load and return a cantools Database. Raises FileNotFoundError."""
    p = Path(path) if path else DEFAULT_DBC_PATH
    if not p.exists():
        raise FileNotFoundError(f"DBC not found: {p}")
    db = cantools.database.load_file(str(p))
    log.info("Loaded DBC %s (%d messages)", p, len(db.messages))
    return db


def message_index(db: CanDatabase) -> dict[int, "cantools.database.can.Message"]:
    """Return a dict {frame_id: Message} for fast lookup."""
    return {m.frame_id: m for m in db.messages}


def describe(db: CanDatabase) -> list[dict[str, Any]]:
    """Human-readable summary of the bus: useful for /can/dbc."""
    out: list[dict[str, Any]] = []
    for m in db.messages:
        out.append({
            "frame_id": m.frame_id,
            "frame_id_hex": f"0x{m.frame_id:03X}",
            "name": m.name,
            "length": m.length,
            "comment": m.comment or "",
            "signals": [
                {
                    "name": s.name,
                    "start": s.start,
                    "length": s.length,
                    "scale": s.scale,
                    "offset": s.offset,
                    "unit": s.unit,
                    "byte_order": s.byte_order,
                    "is_signed": s.is_signed,
                } for s in m.signals
            ],
        })
    return out
