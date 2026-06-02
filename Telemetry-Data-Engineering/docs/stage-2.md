# Stage 2 — Real-time Telemetry Streaming + Dashboard

This is the **anchor project** for the platform: a generator-driven,
WebSocket-streaming, SQLite-logged, multi-dashboard telemetry pipeline
that mirrors what a real race team runs trackside.

## Architecture

```
   ┌──────────────────┐
   │ telemetry        │   async generator yielding TelemetrySample objects.
   │ generator        │   CSV-replay (default) or pure synthetic.
   └────────┬─────────┘
            │  ~20 Hz
            ▼
   ┌──────────────────┐     ┌────────────────────┐
   │ TelemetryBroad-  │────▶│ SqliteStore        │   append-only log
   │ caster (async)   │     │ samples / sessions │
   └────┬─────────┬───┘     └────────────────────┘
        │         │
        │         └──▶ LapDeltaCalculator (live, incremental)
        │                            │
        │                            ▼
        │                ┌──────────────────────────┐
        │                │ ConnectionManager        │
        │                │  channel: lap-delta      │──▶ /ws/lap-delta
        │                └──────────────────────────┘
        ▼
   ┌──────────────────────────┐
   │ ConnectionManager        │
   │  channel: telemetry      │──────────────────────▶ /ws/telemetry
   └──────────────────────────┘

                           ┌─────────────┐
                           │ FastAPI     │  /health, /sessions, /live,
                           │ REST router │  /sessions/{id}/samples, /laps
                           └─────────────┘

   Dashboards
   ──────────
   /dashboard            built-in uPlot live page (WebSocket-fed)
   :3000 (Grafana)       professional dashboard, SQLite datasource
```

## Quick start — local Python only

```bash
pip install -r requirements.txt
python -m backend --hz 20
# open http://localhost:8000/dashboard   ← live charts
# open http://localhost:8000/docs        ← OpenAPI / Swagger
```

If `../Lap Time Simulator/data/sim_telemetry.csv` exists, the generator
replays it (physics-correct lap). Otherwise it falls back to synthetic.

## Full stack — docker compose (Grafana included)

```bash
docker compose -f docker/docker-compose.yml up --build
# http://localhost:8000/dashboard   ← uPlot live (WebSocket, ~real-time)
# http://localhost:3000              ← Grafana (admin / admin)
```

Grafana auto-loads:
- a SQLite datasource pointing at the shared `/data/telemetry.db`
- a "Telemetry — Live" dashboard with panels for **speed, RPM,
  throttle/brake overlay, tire temperatures, and lap delta**, plus
  current-state stats and gauges.

The dashboard refreshes at 1 Hz (Grafana's minimum useful cadence for
SQL polling). For sub-second live, watch `/dashboard`.

## Endpoints

| Method | Path | Notes |
| --- | --- | --- |
| GET  | `/health`                       | service status, sample count |
| GET  | `/live`                         | latest sample + current delta |
| GET  | `/sessions`                     | known sessions |
| GET  | `/sessions/{id}`                | one session's metadata |
| GET  | `/sessions/{id}/samples?limit=N`| most-recent N samples (chronological) |
| GET  | `/sessions/{id}/laps`           | per-lap aggregate + best lap |
| WS   | `/ws/telemetry`                 | live TelemetrySample JSON |
| WS   | `/ws/lap-delta`                 | live LapDeltaResult JSON |
| GET  | `/dashboard/*`                  | static uPlot dashboard |

## Wire format

`/ws/telemetry` per-sample payload (Pydantic schema):

```json
{
  "session_id": "live",
  "timestamp": 12.50,
  "speed": 72.4, "speed_kmh": 260.6,
  "rpm": 10500, "gear": 6,
  "throttle": 0.92, "brake": 0.0,
  "distance": 905.4,
  "lat_g": 0.21, "long_g": 0.45,
  "tire_temp_fl": 86.4, "tire_temp_fr": 89.7,
  "tire_temp_rl": 84.9, "tire_temp_rr": 91.2,
  "battery_soc": 0.78, "battery_temp": 52.3,
  "lap": 3
}
```

`/ws/lap-delta` per-sample payload:

```json
{
  "timestamp": 12.50, "lap": 3, "distance": 905.4, "lap_elapsed": 12.5,
  "delta": -0.214,
  "reference_lap": 2, "reference_lap_time": 81.342,
  "lap_completed": false,
  "completed_lap_time": null,
  "new_best": false
}
```

`delta` follows the motorsport convention: **negative = ahead of
reference (faster), positive = behind**.

## Configuration

| Env var | Default | Effect |
| --- | --- | --- |
| `TELEMETRY_SESSION_ID` | `live` | session id stamped on every sample |
| `TELEMETRY_HZ`         | `20`   | broadcast rate |
| `TELEMETRY_CSV`        | auto   | path to a CSV to replay |
| `TELEMETRY_LOOP_LAPS`  | `5`    | how many times to replay the CSV per cycle |
| `TELEMETRY_DURATION_S` | `60`   | synthetic-mode duration |
| `TELEMETRY_DB`         | `data/telemetry.db` | SQLite file path |
| `LOG_LEVEL`            | `INFO` | uvicorn / app log level |

## Tests

```bash
pytest                                  # unit + smoke
pytest tests/test_lap_delta.py -v       # lap-delta unit suite
pytest tests/test_api_smoke.py -v       # REST + WS contract
```

## Why these choices

- **FastAPI** — async-native, OpenAPI for free, WebSocket support is first-class.
- **WebSockets** — telemetry is *push*, not *request/response*; one-second
  polling can't represent a 320 km/h car turning into a 60 km/h hairpin.
- **uPlot** for the in-browser dashboard — only chart lib that comfortably
  sustains 50 Hz × multiple traces × tens of thousands of points.
- **Grafana** as the professional path — it's what every motorsport
  team's data-engineering stack ends up using once volumes grow.
- **SQLite for now** — append-only, single-writer, perfectly fine at
  Stage 2 volumes (≤ 1 MHz). Stage 4 swaps it for TimescaleDB behind
  the same `SqliteStore` / repository interface.
