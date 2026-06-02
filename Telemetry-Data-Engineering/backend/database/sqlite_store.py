"""SQLite repository for telemetry samples (Stage 2).

Stage-2 storage is intentionally simple: one SQLite file, append-only,
indexed by (session_id, timestamp). When we move to Stage 4 we'll swap
this implementation for TimescaleDB/PostgreSQL behind the same
interface — the service layer above doesn't care which backend it is.

Two tables:
  sessions(session_id, name, track, vehicle, started_at, sample_count)
  samples (session_id, timestamp, speed, rpm, gear, throttle, brake,
           distance, x, y, lat_g, long_g,
           tire_temp_fl, tire_temp_fr, tire_temp_rl, tire_temp_rr,
           battery_soc, battery_temp, lap, lap_time)
"""

from __future__ import annotations
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from ..telemetry.schema import TelemetrySample, SessionInfo
from .repository import IngestRun, LapMetric, SessionEvent


_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id   TEXT PRIMARY KEY,
    name         TEXT,
    track        TEXT,
    vehicle      TEXT,
    started_at   REAL,
    sample_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS samples (
    session_id     TEXT NOT NULL,
    timestamp      REAL NOT NULL,
    speed          REAL NOT NULL,
    rpm            REAL NOT NULL,
    gear           INTEGER NOT NULL,
    throttle       REAL NOT NULL,
    brake          REAL NOT NULL,
    distance       REAL,
    x              REAL,
    y              REAL,
    lat_g          REAL,
    long_g         REAL,
    tire_temp_fl   REAL,
    tire_temp_fr   REAL,
    tire_temp_rl   REAL,
    tire_temp_rr   REAL,
    battery_soc    REAL,
    battery_temp   REAL,
    lap            INTEGER DEFAULT 0,
    lap_time       REAL,
    PRIMARY KEY (session_id, timestamp)
);

CREATE INDEX IF NOT EXISTS idx_samples_session_lap
    ON samples (session_id, lap);

-- Stage 4: materialised pipeline outputs --------------------------------

CREATE TABLE IF NOT EXISTS lap_metrics (
    session_id        TEXT NOT NULL,
    lap               INTEGER NOT NULL,
    lap_time          REAL NOT NULL,
    sector_1          REAL,
    sector_2          REAL,
    sector_3          REAL,
    max_speed_kmh     REAL,
    avg_speed_kmh     REAL,
    max_rpm           REAL,
    avg_throttle      REAL,
    avg_brake         REAL,
    full_throttle_pct REAL,
    braking_pct       REAL,
    max_tire_temp     REAL,
    avg_battery_soc   REAL,
    distance_m        REAL,
    samples           INTEGER,
    is_complete       INTEGER DEFAULT 1,
    is_best           INTEGER DEFAULT 0,
    PRIMARY KEY (session_id, lap)
);

CREATE TABLE IF NOT EXISTS session_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    timestamp   REAL NOT NULL,
    lap         INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    payload     TEXT             -- JSON
);
CREATE INDEX IF NOT EXISTS idx_events_session_kind
    ON session_events (session_id, kind);
CREATE INDEX IF NOT EXISTS idx_events_session_ts
    ON session_events (session_id, timestamp);

CREATE TABLE IF NOT EXISTS ingest_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      TEXT NOT NULL,
    source          TEXT NOT NULL,
    started_at      REAL NOT NULL,
    finished_at     REAL,
    status          TEXT NOT NULL DEFAULT 'running',
    n_samples_in    INTEGER DEFAULT 0,
    n_samples_out   INTEGER DEFAULT 0,
    n_lap_metrics   INTEGER DEFAULT 0,
    n_events        INTEGER DEFAULT 0,
    notes           TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_runs_session ON ingest_runs (session_id);
"""


class SqliteStore:
    """Thread-safe SQLite repository."""

    def __init__(self, db_path: str | Path = ":memory:"):
        self.db_path = str(db_path)
        # check_same_thread=False because FastAPI may call us from worker threads
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    # ---------- sessions ----------
    def upsert_session(self, info: SessionInfo) -> None:
        with self._lock:
            self._conn.execute("""
                INSERT INTO sessions (session_id, name, track, vehicle, started_at, sample_count)
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(session_id) DO UPDATE SET
                  name=excluded.name, track=excluded.track,
                  vehicle=excluded.vehicle, started_at=excluded.started_at
            """, (info.session_id, info.name, info.track, info.vehicle,
                  info.started_at))
            self._conn.commit()

    def list_sessions(self) -> list[SessionInfo]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM sessions ORDER BY started_at DESC"
            ).fetchall()
        return [SessionInfo(**dict(r)) for r in rows]

    def get_session(self, session_id: str) -> Optional[SessionInfo]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
        return SessionInfo(**dict(row)) if row else None

    # ---------- samples ----------
    def append_sample(self, sample: TelemetrySample) -> None:
        """Insert one sample. Auto-creates the session if it doesn't exist."""
        cols = list(sample.model_dump().keys())
        cols.remove("session_id"); cols.remove("timestamp")  # primary key
        placeholders = ", ".join("?" * (len(cols) + 2))
        col_list = ", ".join(["session_id", "timestamp"] + cols)
        values = [sample.session_id, sample.timestamp] + [
            getattr(sample, c) for c in cols
        ]
        with self._lock:
            self._conn.execute(
                f"INSERT OR REPLACE INTO samples ({col_list}) VALUES ({placeholders})",
                values,
            )
            # Ensure session exists; bump sample count. Fill the
            # text columns with empty strings so list_sessions doesn't
            # see NULLs that the Pydantic model rejects.
            self._conn.execute("""
                INSERT INTO sessions (session_id, name, track, vehicle,
                                       started_at, sample_count)
                VALUES (?, '', '', '', ?, 1)
                ON CONFLICT(session_id) DO UPDATE SET sample_count = sample_count + 1
            """, (sample.session_id, time.time()))
            self._conn.commit()

    def append_many(self, samples: Iterable[TelemetrySample]) -> int:
        """Bulk insert in a single transaction. Returns count.

        Does NOT call self.append_sample() — that takes self._lock
        internally, and threading.Lock is non-reentrant, so nesting
        would deadlock. Inline the INSERT here instead.
        """
        samples = list(samples)
        if not samples:
            return 0
        first = samples[0]
        cols = list(first.model_dump().keys())
        cols.remove("session_id"); cols.remove("timestamp")
        col_list = ", ".join(["session_id", "timestamp"] + cols)
        placeholders = ", ".join("?" * (len(cols) + 2))
        sql = (f"INSERT OR REPLACE INTO samples ({col_list}) "
               f"VALUES ({placeholders})")

        sessions_touched: dict[str, int] = {}
        for s in samples:
            sessions_touched[s.session_id] = sessions_touched.get(s.session_id, 0) + 1

        with self._lock:
            for s in samples:
                values = [s.session_id, s.timestamp] + [
                    getattr(s, c) for c in cols
                ]
                self._conn.execute(sql, values)
            for sid, inc in sessions_touched.items():
                self._conn.execute("""
                    INSERT INTO sessions (session_id, name, track, vehicle,
                                           started_at, sample_count)
                    VALUES (?, '', '', '', ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET sample_count = sample_count + excluded.sample_count
                """, (sid, time.time(), inc))
            self._conn.commit()
        return len(samples)

    def recent_samples(self, session_id: str,
                       limit: int = 1000) -> list[TelemetrySample]:
        with self._lock:
            rows = self._conn.execute("""
                SELECT * FROM samples
                WHERE session_id = ?
                ORDER BY timestamp DESC
                LIMIT ?
            """, (session_id, limit)).fetchall()
        # reverse so the result is chronological
        return [TelemetrySample(**dict(r)) for r in reversed(rows)]

    def all_samples(self, session_id: str) -> list[TelemetrySample]:
        with self._lock:
            rows = self._conn.execute("""
                SELECT * FROM samples WHERE session_id = ? ORDER BY timestamp
            """, (session_id,)).fetchall()
        return [TelemetrySample(**dict(r)) for r in rows]

    def sample_count(self, session_id: str) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS n FROM samples WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        return int(row["n"])

    # ---------- Stage 4: lap_metrics ----------

    _LAP_METRIC_COLS: tuple[str, ...] = (
        "session_id", "lap", "lap_time", "sector_1", "sector_2", "sector_3",
        "max_speed_kmh", "avg_speed_kmh", "max_rpm",
        "avg_throttle", "avg_brake",
        "full_throttle_pct", "braking_pct",
        "max_tire_temp", "avg_battery_soc",
        "distance_m", "samples", "is_complete", "is_best",
    )

    def upsert_lap_metrics(self, rows: Iterable[LapMetric]) -> int:
        n = 0
        cols = ", ".join(self._LAP_METRIC_COLS)
        placeholders = ", ".join("?" * len(self._LAP_METRIC_COLS))
        updates = ", ".join(f"{c}=excluded.{c}"
                            for c in self._LAP_METRIC_COLS
                            if c not in ("session_id", "lap"))
        sql = (f"INSERT INTO lap_metrics ({cols}) VALUES ({placeholders}) "
               f"ON CONFLICT(session_id, lap) DO UPDATE SET {updates}")
        with self._lock:
            for r in rows:
                self._conn.execute(sql, (
                    r.session_id, r.lap, r.lap_time,
                    r.sector_1, r.sector_2, r.sector_3,
                    r.max_speed_kmh, r.avg_speed_kmh, r.max_rpm,
                    r.avg_throttle, r.avg_brake,
                    r.full_throttle_pct, r.braking_pct,
                    r.max_tire_temp, r.avg_battery_soc,
                    r.distance_m, r.samples,
                    int(r.is_complete), int(r.is_best),
                ))
                n += 1
            self._conn.commit()
        return n

    def list_lap_metrics(self, session_id: str) -> list[LapMetric]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM lap_metrics WHERE session_id = ? ORDER BY lap",
                (session_id,),
            ).fetchall()
        out: list[LapMetric] = []
        for r in rows:
            d = dict(r)
            d["is_complete"] = bool(d.get("is_complete"))
            d["is_best"] = bool(d.get("is_best"))
            out.append(LapMetric(**d))
        return out

    # ---------- Stage 4: session_events ----------

    def insert_events(self, events: Iterable[SessionEvent]) -> int:
        n = 0
        with self._lock:
            for e in events:
                self._conn.execute(
                    "INSERT INTO session_events (session_id, timestamp, lap, kind, payload) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (e.session_id, e.timestamp, e.lap, e.kind,
                     json.dumps(e.payload, default=str)),
                )
                n += 1
            self._conn.commit()
        return n

    def list_events(self, session_id: str,
                    kind: Optional[str] = None) -> list[SessionEvent]:
        with self._lock:
            if kind is None:
                rows = self._conn.execute(
                    "SELECT session_id, timestamp, lap, kind, payload "
                    "FROM session_events WHERE session_id = ? ORDER BY timestamp",
                    (session_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT session_id, timestamp, lap, kind, payload "
                    "FROM session_events WHERE session_id = ? AND kind = ? "
                    "ORDER BY timestamp",
                    (session_id, kind),
                ).fetchall()
        out: list[SessionEvent] = []
        for r in rows:
            d = dict(r)
            payload_raw = d.pop("payload", None)
            try:
                payload = json.loads(payload_raw) if payload_raw else {}
            except (TypeError, ValueError):
                payload = {}
            out.append(SessionEvent(payload=payload, **d))
        return out

    # ---------- Stage 4: ingest_runs ----------

    def start_ingest_run(self, run: IngestRun) -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO ingest_runs "
                " (session_id, source, started_at, status, n_samples_in) "
                "VALUES (?, ?, ?, ?, ?)",
                (run.session_id, run.source,
                 run.started_at or time.time(),
                 run.status or "running",
                 run.n_samples_in),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def finish_ingest_run(self, run_id: int, *,
                          status: str, n_samples_out: int,
                          n_lap_metrics: int, n_events: int,
                          notes: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE ingest_runs SET finished_at=?, status=?, "
                "  n_samples_out=?, n_lap_metrics=?, n_events=?, notes=? "
                "WHERE id=?",
                (time.time(), status, n_samples_out, n_lap_metrics,
                 n_events, notes, run_id),
            )
            self._conn.commit()

    def list_ingest_runs(self, *, limit: int = 50) -> list[IngestRun]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM ingest_runs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [IngestRun(**dict(r)) for r in rows]

    def close(self) -> None:
        self._conn.close()
