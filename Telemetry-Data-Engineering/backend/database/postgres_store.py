"""PostgreSQL / TimescaleDB repository (Stage 4).

Implements the same `TelemetryRepository` Protocol as `SqliteStore` so
the rest of the codebase is backend-agnostic. Uses psycopg (v3) with a
single connection plus a `threading.Lock`; the broadcaster and the API
share one process, so this matches the SQLite story closely.

The Timescale-specific bits (creating the hypertable, etc.) live in
`migrations/0001_postgres_init.sql`. `ensure_schema()` runs it on
startup — idempotent if it's already there.

If `psycopg` isn't installed (e.g. running the SQLite-only path on a
laptop) the import lives behind a try/except so the rest of the app
stays importable.
"""

from __future__ import annotations
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from ..telemetry.schema import SessionInfo, TelemetrySample
from .repository import IngestRun, LapMetric, SessionEvent

log = logging.getLogger(__name__)

try:
    import psycopg                                          # psycopg v3
    from psycopg import sql as _sql                         # noqa: F401
    from psycopg.rows import dict_row
    _HAVE_PG = True
except ImportError:  # pragma: no cover - psycopg optional
    psycopg = None  # type: ignore
    dict_row = None  # type: ignore
    _HAVE_PG = False


MIGRATION = Path(__file__).resolve().parent / "migrations" / "0001_postgres_init.sql"

_SAMPLE_COLS: tuple[str, ...] = (
    "session_id", "timestamp", "speed", "rpm", "gear", "throttle", "brake",
    "distance", "x", "y", "lat_g", "long_g",
    "tire_temp_fl", "tire_temp_fr", "tire_temp_rl", "tire_temp_rr",
    "battery_soc", "battery_temp", "lap", "lap_time",
)


def _ph(n: int) -> str:
    return ", ".join(["%s"] * n)


class PostgresStore:
    """Thread-safe single-connection Postgres / TimescaleDB repository."""

    def __init__(self, dsn: str, *, ensure_schema: bool = True):
        if not _HAVE_PG:
            raise RuntimeError(
                "psycopg is not installed — `pip install psycopg[binary]` to "
                "use the Postgres backend, or use the sqlite:// URL.")
        self.dsn = dsn
        self._conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self._lock = threading.Lock()
        if ensure_schema:
            self.ensure_schema()

    # ---------- bootstrap ----------
    def ensure_schema(self) -> None:
        """Run the migration script. Safe to call repeatedly."""
        if not MIGRATION.exists():
            log.warning("migration file missing: %s", MIGRATION)
            return
        sql_text = MIGRATION.read_text()
        with self._lock, self._conn.cursor() as cur:
            try:
                cur.execute(sql_text)
            except psycopg.errors.UndefinedFile as e:
                # TimescaleDB extension missing — fall back to plain pg.
                log.warning("TimescaleDB unavailable: %s — using plain pg", e)
                cleaned = "\n".join(
                    line for line in sql_text.splitlines()
                    if "create_hypertable" not in line
                    and "EXTENSION IF NOT EXISTS timescaledb" not in line
                )
                cur.execute(cleaned)

    # ---------- sessions ----------
    def upsert_session(self, info: SessionInfo) -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO sessions (session_id, name, track, vehicle, started_at, sample_count) "
                "VALUES (%s, %s, %s, %s, %s, 0) "
                "ON CONFLICT (session_id) DO UPDATE SET "
                "  name = EXCLUDED.name, track = EXCLUDED.track, "
                "  vehicle = EXCLUDED.vehicle, started_at = EXCLUDED.started_at",
                (info.session_id, info.name, info.track, info.vehicle,
                 info.started_at),
            )

    def list_sessions(self) -> list[SessionInfo]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM sessions ORDER BY started_at DESC NULLS LAST",
            )
            return [SessionInfo(**dict(r)) for r in cur.fetchall()]

    def get_session(self, session_id: str) -> Optional[SessionInfo]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM sessions WHERE session_id = %s",
                (session_id,),
            )
            r = cur.fetchone()
        return SessionInfo(**dict(r)) if r else None

    # ---------- samples ----------
    def append_sample(self, sample: TelemetrySample) -> None:
        values = [getattr(sample, c) for c in _SAMPLE_COLS]
        cols = ", ".join(_SAMPLE_COLS)
        updates = ", ".join(f"{c} = EXCLUDED.{c}"
                            for c in _SAMPLE_COLS
                            if c not in ("session_id", "timestamp"))
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO samples ({cols}) VALUES ({_ph(len(_SAMPLE_COLS))}) "
                f"ON CONFLICT (session_id, timestamp) DO UPDATE SET {updates}",
                values,
            )
            cur.execute(
                "INSERT INTO sessions (session_id, started_at, sample_count) "
                "VALUES (%s, %s, 1) "
                "ON CONFLICT (session_id) DO UPDATE SET "
                "  sample_count = sessions.sample_count + 1",
                (sample.session_id, time.time()),
            )

    def append_many(self, samples: Iterable[TelemetrySample]) -> int:
        n = 0
        cols = ", ".join(_SAMPLE_COLS)
        updates = ", ".join(f"{c} = EXCLUDED.{c}"
                            for c in _SAMPLE_COLS
                            if c not in ("session_id", "timestamp"))
        sql_str = (f"INSERT INTO samples ({cols}) VALUES ({_ph(len(_SAMPLE_COLS))}) "
                   f"ON CONFLICT (session_id, timestamp) DO UPDATE SET {updates}")
        with self._lock, self._conn.cursor() as cur:
            for s in samples:
                cur.execute(sql_str, [getattr(s, c) for c in _SAMPLE_COLS])
                n += 1
        return n

    def recent_samples(self, session_id: str, limit: int = 1000
                       ) -> list[TelemetrySample]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM samples WHERE session_id = %s "
                "ORDER BY timestamp DESC LIMIT %s",
                (session_id, limit),
            )
            rows = cur.fetchall()
        return [TelemetrySample(**dict(r)) for r in reversed(rows)]

    def all_samples(self, session_id: str) -> list[TelemetrySample]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM samples WHERE session_id = %s ORDER BY timestamp",
                (session_id,),
            )
            rows = cur.fetchall()
        return [TelemetrySample(**dict(r)) for r in rows]

    def sample_count(self, session_id: str) -> int:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS n FROM samples WHERE session_id = %s",
                (session_id,),
            )
            return int(cur.fetchone()["n"])

    # ---------- lap_metrics ----------
    _LM_COLS: tuple[str, ...] = (
        "session_id", "lap", "lap_time", "sector_1", "sector_2", "sector_3",
        "max_speed_kmh", "avg_speed_kmh", "max_rpm",
        "avg_throttle", "avg_brake",
        "full_throttle_pct", "braking_pct",
        "max_tire_temp", "avg_battery_soc",
        "distance_m", "samples", "is_complete", "is_best",
    )

    def upsert_lap_metrics(self, rows: Iterable[LapMetric]) -> int:
        n = 0
        cols = ", ".join(self._LM_COLS)
        updates = ", ".join(f"{c} = EXCLUDED.{c}"
                            for c in self._LM_COLS
                            if c not in ("session_id", "lap"))
        sql_str = (
            f"INSERT INTO lap_metrics ({cols}) VALUES ({_ph(len(self._LM_COLS))}) "
            f"ON CONFLICT (session_id, lap) DO UPDATE SET {updates}"
        )
        with self._lock, self._conn.cursor() as cur:
            for r in rows:
                cur.execute(sql_str, [getattr(r, c) for c in self._LM_COLS])
                n += 1
        return n

    def list_lap_metrics(self, session_id: str) -> list[LapMetric]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM lap_metrics WHERE session_id = %s ORDER BY lap",
                (session_id,),
            )
            return [LapMetric(**dict(r)) for r in cur.fetchall()]

    # ---------- session_events ----------
    def insert_events(self, events: Iterable[SessionEvent]) -> int:
        n = 0
        with self._lock, self._conn.cursor() as cur:
            for e in events:
                cur.execute(
                    "INSERT INTO session_events "
                    "  (session_id, timestamp, lap, kind, payload) "
                    "VALUES (%s, %s, %s, %s, %s::jsonb)",
                    (e.session_id, e.timestamp, e.lap, e.kind,
                     json.dumps(e.payload, default=str)),
                )
                n += 1
        return n

    def list_events(self, session_id: str, kind: Optional[str] = None
                    ) -> list[SessionEvent]:
        with self._lock, self._conn.cursor() as cur:
            if kind is None:
                cur.execute(
                    "SELECT session_id, timestamp, lap, kind, payload "
                    "FROM session_events WHERE session_id = %s "
                    "ORDER BY timestamp",
                    (session_id,),
                )
            else:
                cur.execute(
                    "SELECT session_id, timestamp, lap, kind, payload "
                    "FROM session_events WHERE session_id = %s AND kind = %s "
                    "ORDER BY timestamp",
                    (session_id, kind),
                )
            rows = cur.fetchall()
        out: list[SessionEvent] = []
        for r in rows:
            d = dict(r)
            payload = d.pop("payload", None) or {}
            out.append(SessionEvent(payload=payload, **d))
        return out

    # ---------- ingest_runs ----------
    def start_ingest_run(self, run: IngestRun) -> int:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ingest_runs "
                "  (session_id, source, started_at, status, n_samples_in) "
                "VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (run.session_id, run.source,
                 run.started_at or time.time(),
                 run.status or "running", run.n_samples_in),
            )
            return int(cur.fetchone()["id"])

    def finish_ingest_run(self, run_id: int, *,
                          status: str, n_samples_out: int,
                          n_lap_metrics: int, n_events: int,
                          notes: str = "") -> None:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "UPDATE ingest_runs SET finished_at=%s, status=%s, "
                "  n_samples_out=%s, n_lap_metrics=%s, n_events=%s, notes=%s "
                "WHERE id=%s",
                (time.time(), status, n_samples_out, n_lap_metrics,
                 n_events, notes, run_id),
            )

    def list_ingest_runs(self, *, limit: int = 50) -> list[IngestRun]:
        with self._lock, self._conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM ingest_runs ORDER BY id DESC LIMIT %s",
                (limit,),
            )
            return [IngestRun(**dict(r)) for r in cur.fetchall()]

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:                  # noqa: BLE001
            pass
