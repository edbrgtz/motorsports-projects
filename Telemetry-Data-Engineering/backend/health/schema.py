"""Health value types (Stage 5C).

Kept separate from the collector / rules so anything in the codebase
can import these without pulling psutil.
"""

from __future__ import annotations
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class Severity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertState(str, Enum):
    FIRING = "firing"
    RESOLVED = "resolved"


# ---------- snapshot ----------

@dataclass
class HealthSnapshot:
    """One observation of the platform at a moment in time.

    Anything we don't have a measurement for is `None` — rules know
    to skip those rather than treat them as zero.
    """
    timestamp: float

    # Brief's metrics
    camera_latency_ms: Optional[float] = None
    dropped_packets: Optional[int] = None
    sensor_failures: Optional[int] = None
    cpu_pct: Optional[float] = None
    gpu_temp_c: Optional[float] = None

    # Platform-internal metrics
    memory_pct: Optional[float] = None
    process_rss_mb: Optional[float] = None
    thread_count: Optional[int] = None

    # Telemetry stream
    samples_streamed: int = 0
    last_sample_age_s: Optional[float] = None     # how long since last sample
    stream_hz: Optional[float] = None             # samples/sec (sliding)

    # WebSocket
    ws_telemetry_clients: int = 0
    ws_can_clients: int = 0
    ws_alerts_clients: int = 0

    # Storage
    db_write_latency_ms: Optional[float] = None

    # CAN (if Stage 5A is active)
    can_frames_in: Optional[int] = None
    can_frames_decoded: Optional[int] = None
    can_decode_errors: Optional[int] = None
    can_unknown_id: Optional[int] = None

    # Process / runtime
    uptime_s: float = 0.0
    fail_safe: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


# ---------- alerts ----------

@dataclass
class Alert:
    rule_id: str
    severity: Severity
    state: AlertState
    message: str
    timestamp: float                  # state-transition time
    value: Optional[float] = None     # the offending metric, if relevant
    metric: Optional[str] = None
    threshold: Optional[float] = None
    details: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["severity"] = self.severity.value
        d["state"] = self.state.value
        return d
