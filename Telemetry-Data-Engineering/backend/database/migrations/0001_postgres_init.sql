-- Stage 4 — PostgreSQL / TimescaleDB schema.
--
-- Idempotent: run this against an empty database to provision the
-- repository, or against an existing one as a no-op refresh.
--
-- If the TimescaleDB extension is available we promote `samples` to a
-- hypertable partitioned by `timestamp`; if not we fall back to a
-- plain table with a btree on (session_id, timestamp).

CREATE EXTENSION IF NOT EXISTS timescaledb;

CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    name          TEXT,
    track         TEXT,
    vehicle       TEXT,
    started_at    DOUBLE PRECISION,
    sample_count  BIGINT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS samples (
    session_id     TEXT NOT NULL,
    timestamp      DOUBLE PRECISION NOT NULL,
    speed          DOUBLE PRECISION NOT NULL,
    rpm            DOUBLE PRECISION NOT NULL,
    gear           INTEGER NOT NULL,
    throttle       DOUBLE PRECISION NOT NULL,
    brake          DOUBLE PRECISION NOT NULL,
    distance       DOUBLE PRECISION,
    x              DOUBLE PRECISION,
    y              DOUBLE PRECISION,
    lat_g          DOUBLE PRECISION,
    long_g         DOUBLE PRECISION,
    tire_temp_fl   DOUBLE PRECISION,
    tire_temp_fr   DOUBLE PRECISION,
    tire_temp_rl   DOUBLE PRECISION,
    tire_temp_rr   DOUBLE PRECISION,
    battery_soc    DOUBLE PRECISION,
    battery_temp   DOUBLE PRECISION,
    lap            INTEGER DEFAULT 0,
    lap_time       DOUBLE PRECISION,
    PRIMARY KEY (session_id, timestamp)
);

-- Promote to a TimescaleDB hypertable. Safe to run repeatedly.
SELECT create_hypertable(
    'samples', 'timestamp',
    chunk_time_interval => 3600,    -- 1-hour chunks (timestamp is seconds)
    if_not_exists => TRUE
);

CREATE INDEX IF NOT EXISTS idx_samples_session_lap
    ON samples (session_id, lap);

CREATE TABLE IF NOT EXISTS lap_metrics (
    session_id        TEXT NOT NULL,
    lap               INTEGER NOT NULL,
    lap_time          DOUBLE PRECISION NOT NULL,
    sector_1          DOUBLE PRECISION,
    sector_2          DOUBLE PRECISION,
    sector_3          DOUBLE PRECISION,
    max_speed_kmh     DOUBLE PRECISION,
    avg_speed_kmh     DOUBLE PRECISION,
    max_rpm           DOUBLE PRECISION,
    avg_throttle      DOUBLE PRECISION,
    avg_brake         DOUBLE PRECISION,
    full_throttle_pct DOUBLE PRECISION,
    braking_pct       DOUBLE PRECISION,
    max_tire_temp     DOUBLE PRECISION,
    avg_battery_soc   DOUBLE PRECISION,
    distance_m        DOUBLE PRECISION,
    samples           INTEGER,
    is_complete       BOOLEAN DEFAULT TRUE,
    is_best           BOOLEAN DEFAULT FALSE,
    PRIMARY KEY (session_id, lap)
);

CREATE TABLE IF NOT EXISTS session_events (
    id          BIGSERIAL PRIMARY KEY,
    session_id  TEXT NOT NULL,
    timestamp   DOUBLE PRECISION NOT NULL,
    lap         INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    payload     JSONB
);
CREATE INDEX IF NOT EXISTS idx_events_session_kind
    ON session_events (session_id, kind);
CREATE INDEX IF NOT EXISTS idx_events_session_ts
    ON session_events (session_id, timestamp);

CREATE TABLE IF NOT EXISTS ingest_runs (
    id              BIGSERIAL PRIMARY KEY,
    session_id      TEXT NOT NULL,
    source          TEXT NOT NULL,
    started_at      DOUBLE PRECISION NOT NULL,
    finished_at     DOUBLE PRECISION,
    status          TEXT NOT NULL DEFAULT 'running',
    n_samples_in    BIGINT DEFAULT 0,
    n_samples_out   BIGINT DEFAULT 0,
    n_lap_metrics   BIGINT DEFAULT 0,
    n_events        BIGINT DEFAULT 0,
    notes           TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_runs_session ON ingest_runs (session_id);
