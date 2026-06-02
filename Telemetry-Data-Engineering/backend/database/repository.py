"""Storage abstraction (Stage 4).

Every backend — SQLite, Postgres/TimescaleDB, future S3 + Parquet — talks
to the rest of the system through this `TelemetryRepository` Protocol.
The API layer, the broadcaster, and the pipelines all import from here
rather than the concrete class, so the choice of database is a wiring
detail.

The Protocol intentionally stays minimal at the read/write layer
(`upsert_session`, `append_sample`, `recent_samples`, `all_samples`, …)
and adds Stage-4 surface for materialised pipeline outputs:

  - `lap_metrics` — per-lap rolled-up KPIs the dashboard reads instead
    of recomputing on the fly.
  - `session_events` — discrete events (sector crossings, pit entry,
    off-track, big-brake) emitted by the processing layer.
  - `ingest_runs` — provenance: which source, when, how many rows,
    status. So we can answer "where did this data come from?" in prod.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional, Protocol, runtime_checkable

from ..telemetry.schema import SessionInfo, TelemetrySample


# ---------- value types ----------

@dataclass
class LapMetric:
    """One row of the `lap_metrics` table."""
    session_id: str
    lap: int
    lap_time: float
    sector_1: Optional[float] = None
    sector_2: Optional[float] = None
    sector_3: Optional[float] = None
    max_speed_kmh: float = 0.0
    avg_speed_kmh: float = 0.0
    max_rpm: float = 0.0
    avg_throttle: float = 0.0
    avg_brake: float = 0.0
    full_throttle_pct: float = 0.0
    braking_pct: float = 0.0
    max_tire_temp: Optional[float] = None
    avg_battery_soc: Optional[float] = None
    distance_m: float = 0.0
    samples: int = 0
    is_complete: bool = True
    is_best: bool = False


@dataclass
class SessionEvent:
    """One row of the `session_events` table."""
    session_id: str
    timestamp: float            # seconds since session start
    lap: int
    kind: str                   # "sector_crossing" | "pit_entry" | "pit_exit"
                                # | "off_track" | "hard_brake" | "lap_start" …
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class IngestRun:
    """One row of the `ingest_runs` provenance table."""
    id: Optional[int] = None
    session_id: str = ""
    source: str = ""            # "csv:<filename>" | "ws:live" | "manual"
    started_at: float = 0.0
    finished_at: Optional[float] = None
    status: str = "running"     # "running" | "ok" | "failed"
    n_samples_in: int = 0
    n_samples_out: int = 0      # after cleaning
    n_lap_metrics: int = 0
    n_events: int = 0
    notes: str = ""


# ---------- the Protocol ----------

@runtime_checkable
class TelemetryRepository(Protocol):
    """The contract every storage backend honours."""

    # ---- sessions ----
    def upsert_session(self, info: SessionInfo) -> None: ...
    def list_sessions(self) -> list[SessionInfo]: ...
    def get_session(self, session_id: str) -> Optional[SessionInfo]: ...

    # ---- samples (raw telemetry) ----
    def append_sample(self, sample: TelemetrySample) -> None: ...
    def append_many(self, samples: Iterable[TelemetrySample]) -> int: ...
    def recent_samples(self, session_id: str,
                       limit: int = 1000) -> list[TelemetrySample]: ...
    def all_samples(self, session_id: str) -> list[TelemetrySample]: ...
    def sample_count(self, session_id: str) -> int: ...

    # ---- Stage-4 surface: materialised pipeline outputs ----
    def upsert_lap_metrics(self, rows: Iterable[LapMetric]) -> int: ...
    def list_lap_metrics(self, session_id: str) -> list[LapMetric]: ...

    def insert_events(self, events: Iterable[SessionEvent]) -> int: ...
    def list_events(self, session_id: str,
                    kind: Optional[str] = None) -> list[SessionEvent]: ...

    def start_ingest_run(self, run: IngestRun) -> int: ...
    def finish_ingest_run(self, run_id: int, *,
                          status: str, n_samples_out: int,
                          n_lap_metrics: int, n_events: int,
                          notes: str = "") -> None: ...
    def list_ingest_runs(self, *, limit: int = 50) -> list[IngestRun]: ...

    def close(self) -> None: ...
