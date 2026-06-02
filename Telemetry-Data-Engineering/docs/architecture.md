# Architecture

A single-process FastAPI app at the centre, with a small set of
explicit Protocol interfaces between layers. Everything else is
either a static dashboard (browser, Grafana) or a sidecar
(Postgres/TimescaleDB, Airflow).

## Process map

```
                    ┌────────────────────────────────────────┐
                    │ FastAPI app (backend.api.app)          │
                    │                                        │
                    │ ┌──────────────┐  ┌───────────────┐    │
                    │ │ Broadcaster  │  │ HealthSuper-  │    │
                    │ │ async loop   │  │ visor (1 Hz)  │    │
                    │ └──────┬───────┘  └──────┬────────┘    │
                    │        │                  │            │
                    │ ┌──────┴───────┐  ┌──────┴────────┐    │
                    │ │ CAN Router   │  │  Watchdog     │    │
                    │ │ (optional)   │  └──────┬────────┘    │
                    │ └──────┬───────┘         │             │
                    │        │                  │            │
                    │        ▼                  ▼            │
                    │ ┌────────────────────────────────┐     │
                    │ │   ConnectionManager  (WS fan-) │     │
                    │ │   /ws/telemetry  /ws/lap-delta │     │
                    │ │   /ws/anomalies  /ws/can       │     │
                    │ │   /ws/alerts     /ws/health    │     │
                    │ └──────────────┬─────────────────┘     │
                    │                ▼                       │
                    │ ┌────────────────────────────────┐     │
                    │ │ TelemetryRepository (Protocol) │     │
                    │ │   SqliteStore | PostgresStore  │     │
                    │ └────────────────────────────────┘     │
                    └────────────────────────────────────────┘
                                  │
                                  ▼
                       PostgreSQL + TimescaleDB
```

## Interfaces (the seams that matter)

| Protocol | Purpose | Implementations |
|---|---|---|
| `backend.database.repository.TelemetryRepository` | storage for samples, lap_metrics, events, ingest_runs | `SqliteStore`, `PostgresStore` |
| `analytics.predictive.models.PredictorBundle`     | persistable ML bundle of 4 predictors | joblib files in `$TELEMETRY_MODELS_DIR` |
| `backend.health.alerts.AlertSink`                 | one delivery target for an alert | `LogSink`, `FileSink`, `WebhookSink`, `WebSocketSink`, `CallbackSink` |
| `backend.health.rules.HealthRule`                 | a predicate + severity + hysteresis | 10 default rules + custom |
| `can.BusABC` (python-can)                          | low-level bus | `virtual`, `socketcan`, `pcan`, `socketcand`, … |

## Port map

| Port | Service | Where |
|---|---|---|
| 8000 | FastAPI app + dashboard SPA | `backend/__main__.py` |
| 3000 | Grafana                      | `docker/docker-compose.yml` |
| 5432 | Postgres + TimescaleDB       | `docker/docker-compose.yml` |
| 8080 | Airflow webserver            | `docker/docker-compose.yml` |

## Environment variables

Stage-by-stage; defaults make the platform run with no configuration.

| Stage | Var | Default | Effect |
|---|---|---|---|
| 2 | `TELEMETRY_SESSION_ID` | `live` | session id stamped on every sample |
| 2 | `TELEMETRY_HZ`         | `20`   | broadcast rate |
| 2 | `TELEMETRY_CSV`        | auto-detect sibling sim CSV | path to replay |
| 2 | `TELEMETRY_LOOP_LAPS`  | `5` | cycles when replaying CSV |
| 2 | `TELEMETRY_DURATION_S` | `60` | synthetic-mode lap duration |
| 4 | `TELEMETRY_DB_URL`     | unset | `postgresql://…` overrides SQLite |
| 4 | `TELEMETRY_DB`         | `data/telemetry.db` | SQLite fallback path |
| 5A | `CAN_BUS_SPEC`        | unset | enables CAN router (`virtual://…`, `socketcan://can0`, …) |
| 5A | `CAN_SESSION_ID`      | `<session>-can` | session id stamped on CAN-derived samples |
| 5A | `CAN_SNAPSHOT_HZ`     | `20` | snapshot emit rate |
| 5A | `CAN_PERSIST`         | `1` | persist CAN-derived samples to the store |
| 5A | `CAN_DEMO_PUBLISHER`  | `0` | drive the virtual bus from the generator |
| 5B | `TELEMETRY_MODELS_DIR`| `data/models` | persistence dir for joblib bundles |
| 5C | `HEALTH_TICK_S`       | `1.0` | supervisor period |
| 5C | `HEALTH_ALERT_LOG`    | unset | JSONL alert log file path |
| 5C | `HEALTH_ALERT_WEBHOOK`| unset | POST URL for alerts |
|   | `LOG_LEVEL`           | `INFO` | uvicorn + app log level |

## Data model

```
sessions(session_id PK, name, track, vehicle, started_at, sample_count)

samples(session_id, timestamp, speed, rpm, gear, throttle, brake,
        distance, x, y, lat_g, long_g,
        tire_temp_fl, tire_temp_fr, tire_temp_rl, tire_temp_rr,
        battery_soc, battery_temp, lap, lap_time,
        PRIMARY KEY (session_id, timestamp))
   ↳ TimescaleDB hypertable on `timestamp` when running on PG

lap_metrics(session_id, lap, lap_time, sector_1/2/3,
            max/avg_speed_kmh, max_rpm, avg_throttle, avg_brake,
            full_throttle_pct, braking_pct,
            max_tire_temp, avg_battery_soc, distance_m,
            samples, is_complete, is_best,
            PRIMARY KEY (session_id, lap))

session_events(id, session_id, timestamp, lap, kind, payload JSONB)
   ↳ kinds: lap_start, sector_crossing, hard_brake, pit_entry,
            pit_exit, off_track

ingest_runs(id, session_id, source, started_at, finished_at, status,
            n_samples_in, n_samples_out, n_lap_metrics, n_events, notes)
```

## Threading model

- One asyncio event loop runs the FastAPI app, the broadcaster
  background task, the CAN router (with a python-can Notifier on a
  worker thread that pushes into an asyncio.Queue), the CAN
  publisher (if enabled), and the health supervisor periodic loop.
- The SQLite store uses a single `sqlite3.Connection` guarded by a
  `threading.Lock` (FastAPI may call into it from a thread pool).
- The Postgres store uses one psycopg connection in autocommit mode,
  also lock-guarded.

## Failure modes + recovery

| Scenario | What happens | Recovery |
|---|---|---|
| Slow WebSocket client | `ConnectionManager.broadcast` evicts dead clients on send failure | automatic |
| Telemetry stream stalls | `stream_stalled` rule fires → critical alert + watchdog restarts broadcaster | automatic up to `max_restarts`; then fail-safe |
| CAN bus stops sending | `last_sample_age_s` grows → router status shows stale; broadcaster keeps running on its own | operator |
| `psycopg` connection drops | Repository methods raise; the broadcaster logs and continues, samples missed | reconnect on next restart |
| Pipeline raises mid-flight | `run_pipeline` writes `failed` status to `ingest_runs` with notes | manual reprocess (`POST /pipelines/run`) |
| Webhook sink times out | `WebhookSink` swallows and logs; other sinks still receive | operator (check webhook) |
| Model loaded from disk fails | API path always retrains on the fly → fallback returns small-data heuristic | next request retrains |

## Where to start reading

1. `backend/api/app.py` — wires everything into one FastAPI app.
2. `backend/websocket/server.py` — the broadcaster + WS contracts.
3. `backend/database/repository.py` — the abstraction every other
   stage depends on.
4. `pipelines/pipeline.py` — the four-stage data pipeline.
5. `backend/health/service.py` — the supervisor loop.
