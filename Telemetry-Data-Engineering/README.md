# Motorsport Telemetry & Data Engineering Platform

A production-shaped motorsport telemetry stack — the engineering
infrastructure side of race-car software. Built end-to-end:

  CAN bus → live ingestion → cleaning + storage → analytics
        → predictive models → autonomous health monitoring → dashboards

Same architecture every real team's vendor stack (Cosworth Pi, MoTeC,
AIM RaceStudio) ends up implementing — open and inspectable, with
every layer covered by unit tests and runbook docs.

## 30-second quickstart

Pick one of three paths depending on what you want to see:

```bash
# 1. Pure-Python demo, no Docker required (~ 2 seconds)
make demo

# 2. Local FastAPI server with the browser dashboard
make serve         # then open http://localhost:8000/dashboard

# 3. Full docker stack — Postgres + Grafana + Airflow + backend
make docker-up
# dashboard:  http://localhost:8000/dashboard
# Grafana:    http://localhost:3000   (admin / admin)
# Airflow:    http://localhost:8080   (admin / admin)
```

The pure-Python demo generates 5 laps of synthetic telemetry, runs
the cleaning pipeline, computes lap analytics, trains the predictive
models, projects a 10-lap strategy, and writes a `session-report.md`
to `data/demo/`. Every stage exercised in one command.

## Architecture

```
                ┌──────────────────────┐
   CSV upload   │ INGESTION            │   python-can virtual / SocketCAN
   CAN frames ──│   CSV / inbox poller │── CAN bus (DBC-decoded)
   ECU stream   │   WebSocket / live   │
                └──────────┬───────────┘
                           ▼
                ┌──────────────────────┐
                │ CLEANING             │   dedup ts, fill short gaps,
                │   (Pandas)           │   bounds-check, clip pedals
                └──────────┬───────────┘
                           ▼
                ┌──────────────────────┐
                │ STORAGE              │   TelemetryRepository protocol
                │   SqliteStore        │     samples (TS hypertable on PG)
                │   PostgresStore (TS) │     lap_metrics
                │                      │     session_events
                │                      │     ingest_runs
                └──────────┬───────────┘
                           ▼
        ┌──────────────────┼─────────────────────────┐
        ▼                  ▼                          ▼
 ┌──────────────┐  ┌──────────────┐         ┌──────────────────┐
 │ ANALYTICS    │  │ PREDICTIVE   │         │ HEALTH SUPERVISOR│
 │  lap_summary │  │   lap time   │         │  metrics ⇒ rules │
 │  consistency │  │   tire life  │         │  ⇒ alerts ⇒ sinks│
 │  tire deg    │  │   battery    │         │  + watchdog +    │
 │  anomalies   │  │   overheat   │         │    fail-safe     │
 │  events      │  │   strategy   │         └──────────────────┘
 └──────┬───────┘  └──────┬───────┘
        ▼                  ▼
 ┌──────────────────────────────────────────────────────────────┐
 │ DASHBOARDS                                                   │
 │   /dashboard      Live + Analysis + Report + CAN + Strategy │
 │                   + Health (six tabs, WS-driven)             │
 │   Grafana :3000   Live + Analytics + Pipeline boards         │
 │   /status         one-call platform-wide health JSON         │
 └──────────────────────────────────────────────────────────────┘
                           ▲
 ┌──────────────────────────────────────────────────────────────┐
 │ AIRFLOW                                                       │
 │   csv_inbox_ingest         every 15 min  → ingest /inbox/*.csv │
 │   nightly_session_rollup   02:00 UTC     → recompute metrics  │
 └──────────────────────────────────────────────────────────────┘
```

## Stages

The platform was built up the way a real team's stack actually
evolves. Each stage stands on its own and ships an artifact:

| Stage | Theme | Status | Deep doc |
|------:|---|:---:|---|
| 1 | Telemetry generator (CSV replay + synthetic) | ✅ | — |
| 2 | Real-time streaming (FastAPI + WebSocket + uPlot + Grafana) | ✅ | [stage-2.md](docs/stage-2.md) |
| 3 | Analytics engine (lap, consistency, tire, anomalies, reports) | ✅ | [stage-3.md](docs/stage-3.md) |
| 4 | Data pipeline engineering (Pandas → PG/TimescaleDB → Airflow) | ✅ | [stage-4.md](docs/stage-4.md) |
| 5A | CAN bus integration (python-can + cantools + DBC) | ✅ | [stage-5a.md](docs/stage-5a.md) |
| 5B | Predictive analytics + strategy simulator (scikit-learn) | ✅ | [stage-5b.md](docs/stage-5b.md) |
| 5C | Autonomous monitoring (rules, alerts, watchdog, fail-safe) | ✅ | [stage-5c.md](docs/stage-5c.md) |
| 6 | Capstone integration + portfolio packaging | ✅ | [stage-6.md](docs/stage-6.md) |

## What this can do, at a glance

| Capability | Where it lives |
|---|---|
| Live telemetry at 20–50 Hz over WebSocket          | `backend/websocket/server.py` |
| CAN-bus decode (virtual + SocketCAN + PCAN) via DBC | `backend/can/` |
| TimescaleDB hypertable on raw samples              | `backend/database/postgres_store.py` |
| Lap metrics + sector breakdown + best/optimal lap  | `analytics/lap_analysis/` |
| Driver consistency scoring (σ formula + jerk)      | `analytics/driver/consistency.py` |
| Tire degradation linear fit + plain-English verdict | `analytics/tire_analysis/degradation.py` |
| Anomaly detection (rolling z-score + hard bounds)  | `analytics/anomaly_detection/` |
| Lap-time / tire-life / battery / overheat models   | `analytics/predictive/models.py` |
| Pit-stop + energy strategy simulation              | `analytics/predictive/strategy.py` |
| Health monitoring + watchdog + fail-safe banner    | `backend/health/` |
| Airflow nightly rollup + 15-min inbox ingest       | `airflow/dags/` |
| Session report (JSON + markdown)                   | `analytics/reports/session_report.py` |
| Six-tab browser dashboard (uPlot)                  | `frontend/dashboard/` |
| Three Grafana boards (Live / Analytics / Pipeline) | `docker/grafana/dashboards/` |
| Unified `/status` integration probe                | `backend/api/status_routes.py` |

## Endpoints overview

```
GET  /health                                       Stage-2 liveness probe
GET  /status                                       Stage-6 platform rollup
GET  /sessions, /sessions/{id}/samples, …          Stage-2/3 read API
POST /ingest/csv?session_id=…                      Stage-4 CSV upload
POST /pipelines/run?session_id=…                   Stage-4 reprocess
GET  /sessions/{id}/lap-metrics                    Stage-4 rollups
GET  /sessions/{id}/events                         Stage-4 events
GET  /sessions/{id}/report[.md]                    Stage-3 session report
GET  /sessions/{id}/predict/{lap-time,tire-life,…} Stage-5B
GET  /sessions/{id}/strategy/pit?horizon=&…        Stage-5B
POST /predictive/train?session_id=…                Stage-5B persist
GET  /can/status, /can/dbc                         Stage-5A
GET  /health/metrics, /health/rules, /health/state Stage-5C
POST /health/inject                                Stage-5C external metrics
WS   /ws/telemetry, /ws/lap-delta, /ws/anomalies   Stage-2/3 streams
WS   /ws/can                                       Stage-5A decoded frames
WS   /ws/alerts, /ws/health                        Stage-5C
GET  /dashboard/*                                  static SPA
```

## Why this is portfolio-worthy

The brief's own advice was: don't try to win on fancy UI or
complicated ML. The edge is supposed to come from clean
architecture, real-time streaming, engineering-grade analysis,
strong documentation, scalable backends. This repo is built around
exactly those:

- **Clean architecture** — every stage has a Protocol/interface
  (`TelemetryRepository`, `AlertSink`, `HealthRule`) so the layer
  below it is swappable. SQLite ↔ Postgres, virtual CAN ↔ real
  SocketCAN, in-memory log sink ↔ webhook ↔ file sink — all without
  touching the layer above.
- **Real-time streaming** — sub-50ms WebSocket fan-out from a single
  asyncio broadcaster, dead-client eviction so one slow tab can't
  stall the room, six WS channels (`/ws/telemetry`, `/ws/lap-delta`,
  `/ws/anomalies`, `/ws/can`, `/ws/alerts`, `/ws/health`).
- **Engineering-grade analysis** — population σ for lap-time
  consistency (the actual race-engineering convention), 3-sector
  splits + theoretical optimal lap (sum of best sectors), rolling
  z-score spike detection with hysteresis so dashboards don't
  flicker, lap-delta vs auto-promoted reference lap.
- **Scalable backend** — TimescaleDB hypertable on `samples`,
  materialised `lap_metrics` table off the hot path for Grafana,
  ingest_runs provenance table, async pipelines with explicit
  cleaning stages, Airflow scheduling.
- **Documentation density** — every stage ships a runbook (see
  `docs/`), every module has a header that says *what it does and
  why*, and every test is one focused proposition.

## Tests

```
make test        # full suite — 184 tests, ~10s
```

Coverage per stage:

| Stage | Tests | What they prove |
|------:|:-----:|---|
| 2 | 16 | broadcaster fan-out, lap-delta, REST + WS contract |
| 3 | 47 | lap summary, consistency, tire deg, anomalies, reports, API |
| 4 | 36 | repository protocol, cleaner, rollups, events, pipeline, ingest API |
| 5A | 26 | DBC parse, decoder, source, publisher, router e2e |
| 5B | 29 | features, four predictors, strategy, API |
| 5C | 28 | rules + hysteresis, alerts + sinks, watchdog, API |

## Configuration cheat sheet

| Env var | Default | Effect |
|---|---|---|
| `TELEMETRY_DB_URL`    | unset → SQLite | `postgresql://…` switches to Postgres/TimescaleDB |
| `TELEMETRY_DB`        | `data/telemetry.db` | SQLite path (fallback) |
| `TELEMETRY_SESSION_ID`| `live` | session id for the live broadcaster |
| `TELEMETRY_HZ`        | `20` | broadcast rate |
| `TELEMETRY_CSV`       | auto | replay this CSV instead of synthetic |
| `CAN_BUS_SPEC`        | unset | `virtual://…`, `socketcan://can0`, … |
| `CAN_DEMO_PUBLISHER`  | `0`  | drive the virtual bus from the generator |
| `HEALTH_TICK_S`       | `1.0` | supervisor period |
| `HEALTH_ALERT_LOG`    | unset | JSONL audit-log file |
| `HEALTH_ALERT_WEBHOOK`| unset | POST every alert here |
| `TELEMETRY_MODELS_DIR`| `data/models` | where the predictive bundles persist |

## Directory layout

```
backend/         FastAPI app, WebSocket broadcaster, CAN, health, demo
analytics/       Lap, consistency, tire, anomaly, predictive, reports
pipelines/       Ingestion (CSV/inbox), cleaning, processing
airflow/dags/    nightly_session_rollup, csv_inbox_ingest
frontend/dashboard/    Six-tab browser UI (uPlot, marked)
docker/          Dockerfile, docker-compose, Grafana provisioning + boards
docs/            Per-stage runbooks + architecture + portfolio docs
tests/           184 tests across the platform
```

## Roadmap (post-Stage 6)

This repo intentionally stops at Stage 6 — the architecture is clean
enough that the next steps are configuration, not redesign. Plausible
follow-ups in the same style:

- ROS2 bridge as another ingestion source for Formula Student
  Driverless integration
- Per-track sector definitions (replace the equal-distance default)
- Replay-mode endpoint (`POST /sessions/{id}/replay?start=&hz=`)
- A small Grafana → ChatOps webhook in the supervisor sinks list
