# Stage 4 — Data Pipeline Engineering

Production-shaped infrastructure: a typed storage layer with two
interchangeable backends (SQLite for local, PostgreSQL/TimescaleDB for
real), a four-stage data pipeline, REST upload + reprocess endpoints,
and Airflow DAGs that ingest CSVs every 15 minutes and re-roll
materialised analytics nightly.

## Architecture

```
   ECU / Generator / CSV upload
            │
            ▼
   ┌─────────────────┐
   │ INGESTION       │  pipelines.ingestion.csv_ingest
   │                 │  pipelines.ingestion.inbox (Airflow DAG)
   └────────┬────────┘
            ▼
   ┌─────────────────┐
   │ CLEANING        │  pipelines.cleaning.cleaner
   │                 │   - missing required fields  → drop
   │                 │   - duplicate timestamps     → keep last
   │                 │   - short gaps (≤ 3 samples) → forward-fill
   │                 │   - pedal / SoC out of [0,1] → clip
   │                 │   - bounds violations        → drop
   └────────┬────────┘
            ▼
   ┌─────────────────┐
   │ PROCESSING      │  pipelines.processing.rollups   → lap_metrics
   │                 │  pipelines.processing.events    → session_events
   │                 │  (uses Stage-3 lap analyser)
   └────────┬────────┘
            ▼
   ┌─────────────────┐
   │ STORAGE         │  backend.database.factory.get_store(url)
   │                 │   - SqliteStore                (sqlite:///…)
   │                 │   - PostgresStore (TimescaleDB) (postgresql://…)
   │                 │  Tables: sessions, samples (hypertable),
   │                 │          lap_metrics, session_events, ingest_runs
   └────────┬────────┘
            ▼
   ┌─────────────────┐
   │ ANALYTICS       │  Stage-3 modules (already built)
   └────────┬────────┘
            ▼
   ┌─────────────────┐
   │ VISUALIZATION   │  Browser dashboard + Grafana
   │                 │   - Live (Stage 2)
   │                 │   - Analytics (Stage 3)
   │                 │   - Pipeline   (Stage 4, new)
   └─────────────────┘
```

## Storage abstraction

`backend.database.repository.TelemetryRepository` is a Protocol both
backends implement:

| Backend | URL example | Best for |
|---|---|---|
| `SqliteStore` | `sqlite:///data/telemetry.db` | local dev, single-file demos |
| `PostgresStore` (TimescaleDB) | `postgresql://telemetry:telemetry@timescaledb:5432/telemetry` | docker-compose, real volumes |

Pick via env var `TELEMETRY_DB_URL`. Stage-4 schema lives in
`backend/database/migrations/0001_postgres_init.sql` — idempotent,
auto-runs on `PostgresStore` instantiation, promotes `samples` to a
TimescaleDB hypertable when the extension is available.

## Pipeline orchestrator

```python
from backend.database.factory import get_store
from pipelines.pipeline import run_pipeline, run_pipeline_from_repo

repo = get_store("postgresql://telemetry:telemetry@localhost/telemetry")

# from raw input
run_pipeline(repo, samples, session_id="q1", source="csv:trace.csv")

# from existing raw samples in the DB
run_pipeline_from_repo(repo, "q1", source="nightly")
```

Every run records a row in `ingest_runs` (source, status, counts,
notes) so an operator can answer "did the 02:00 batch finish on
time?".

## REST surface (additions)

| Method | Path | Effect |
|---|---|---|
| `POST` | `/ingest/csv?session_id=…` | multipart upload, full pipeline |
| `POST` | `/pipelines/run?session_id=…` | reprocess an existing session |
| `GET`  | `/sessions/{id}/lap-metrics` | materialised rollups |
| `GET`  | `/sessions/{id}/events?kind=…` | detected events, optionally filtered |
| `GET`  | `/pipelines/runs?limit=…` | ingest provenance history |

CSV alias support: the ingestor accepts `time_s`/`speed_ms`/etc. — the
same naming the Lap-Time-Simulator emits — and falls back to
`speed_kmh / 3.6` if `speed` is missing.

## Airflow

Two DAGs live in `airflow/dags/`:

| DAG | Schedule | Job |
|---|---|---|
| `nightly_session_rollup` | `0 2 * * *` (02:00 UTC) | for every session, recompute lap_metrics + session_events |
| `csv_inbox_ingest` | `*/15 * * * *` | drain `inbox/*.csv`, run pipeline, move to `inbox/processed/` |

In docker-compose:

```
airflow-init  → migrates airflow db, creates admin/admin
airflow-web   → http://localhost:8080
airflow-sch   → scheduler
```

All three share an Airflow image built from `docker/airflow.Dockerfile`
(extends `apache/airflow:2.10.4-python3.11` with the project
requirements pre-installed).

## docker-compose stack

```
timescaledb   PostgreSQL 16 + TimescaleDB    primary storage
backend       FastAPI + WebSocket            ingest + REST + dashboard
grafana       dashboards                     Postgres-first datasource
airflow-init  one-shot                       db migrate + admin user
airflow-web   webserver :8080                DAG UI
airflow-sch   scheduler                      runs the DAGs
```

```bash
docker compose -f docker/docker-compose.yml up --build
```

Three URLs once up:

- http://localhost:8000/dashboard — browser dashboard (Live + Analysis + Report)
- http://localhost:3000 — Grafana (admin / admin)
- http://localhost:8080 — Airflow (admin / admin)

Drop CSVs into `./docker/inbox/` to have the `csv_inbox_ingest` DAG
pick them up on the next 15-minute tick.

## Tests

```
pytest                                  # 101 tests
pytest tests/test_cleaner.py            # cleaning
pytest tests/test_rollups.py            # lap_metrics rollups
pytest tests/test_events.py             # event detection
pytest tests/test_pipeline.py           # full pipeline e2e
pytest tests/test_repository.py         # storage abstraction
pytest tests/test_ingest_api.py         # CSV upload + /pipelines/run
```

## What changed vs Stage 3

- `SqliteStore.append_many` rewrote as a single-transaction bulk insert
  (the previous version nested `threading.Lock` → deadlock; nothing
  exercised this path before Stage 4).
- `run_pipeline` re-stamps cleaned samples with the caller's
  `session_id`, so a CSV with the wrong session id lands in the
  requested one.
- Backend image now packages `pipelines/` alongside `backend/` and
  `analytics/`.

## Why these choices

- **Pandas in cleaning, pure-Python in processing.** Cleaning is
  tabular work that's natural in Pandas; processing is event-driven and
  benefits from explicit imperative code.
- **TimescaleDB hypertable on `timestamp`** keeps the raw `samples`
  table viable at millions of rows per session — same SQL surface as
  vanilla Postgres, with cheap time-range scans.
- **Materialised `lap_metrics` + `session_events`** moves Grafana
  panels off the hot path: SQL aggregations on a few thousand
  lap-metric rows is instant, vs. scanning a million raw samples per
  refresh.
- **Airflow LocalExecutor + Postgres metadata** rather than
  CeleryExecutor — single-host throughput is fine at this scale and
  the operational surface is much smaller.
- **`ingest_runs` provenance** — every run is recorded with source,
  status, counts. This is the table on-call would query first when a
  dashboard "looks wrong".
