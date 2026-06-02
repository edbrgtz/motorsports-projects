# Why this project is portfolio-worthy

A quick reader's guide for recruiters, race-engineering leads, and
Formula Student team principals deciding in five minutes whether
this repo demonstrates the engineering they want.

## In one paragraph

A complete motorsport telemetry platform — the infrastructure that
sits between an ECU on a car and the engineer reading the screen on
the pit wall. Built end-to-end in six stages: a high-rate WebSocket
broadcaster, an analytics engine with real lap / consistency / tire /
anomaly modules, a Pandas + PostgreSQL/TimescaleDB pipeline scheduled
by Airflow, a python-can + DBC-decoded CAN integration that works
against virtual or real hardware, a four-model predictive layer with
a strategy simulator, and an autonomous health supervisor with
rule-based alerts, watchdog, and fail-safe state. 184 tests. Six
runbook documents. One command to demo it all.

## What this actually proves

### Clean architecture
Every layer is hidden behind a Protocol or a tiny dataclass
interface — `TelemetryRepository`, `AlertSink`, `HealthRule`,
`PredictorBundle`. SQLite vs Postgres, virtual vs real CAN, in-memory
log sink vs webhook — the rest of the codebase doesn't have to know.
Two database backends ship; the rest of the app couldn't tell you
which one was running.

### Real-time streaming
Sub-50 ms WebSocket fan-out from a single asyncio broadcaster, six
named channels, dead-client eviction so one slow tab can't stall the
room, browser dashboard sustains 50 Hz × multiple traces on uPlot.
The CAN router does the same with python-can's Notifier on a worker
thread bridged back to asyncio.

### Engineering-grade analysis
Not "we built a chart". The actual race-engineering conventions:

- Population σ (not sample σ) for lap-time consistency.
- Three-sector splits with a *theoretical optimal lap* (sum of best
  sectors).
- Lap delta vs an auto-promoted reference lap, with the motorsport
  sign convention (negative = ahead).
- Rolling z-score spike detection with hysteresis so the dashboard
  doesn't flicker on noise.
- Tire degradation reported as a slope in s/lap plus a plain-English
  verdict (`fresh / in-window / degrading / cliff`).

### Scalable backends
TimescaleDB hypertable on the raw samples table, materialised
`lap_metrics` table off the hot path so Grafana panels query a few
thousand rows instead of millions, `ingest_runs` provenance table for
operational traceability. Airflow DAGs for nightly rollup +
15-minute CSV intake.

### Documentation
Every stage ships a runbook with architecture diagrams, an env-var
matrix, REST + WS surface tables, design rationale, and a "why we
chose this" section. The top-level README and `docs/architecture.md`
exist for someone who's never seen the repo and has five minutes.

## What this is *not*

- **Not a UI portfolio**. The browser dashboard is uPlot + vanilla
  JS deliberately, because the brief said "edge does not come from
  fancy UI".
- **Not a deep-learning showcase**. The predictive layer uses Ridge
  + linear fits because that's what actually works at one-session
  scale, and because the dashboard needs *legible* predictions, not
  black-box ones. Each prediction carries the method that produced
  it.
- **Not a research project**. Every line targets a problem a real
  team's vendor stack already solves — the value is reproducing it
  open, tested, and documented.

## How to evaluate it in five minutes

1. Open `README.md` — confirm the architecture diagram and the
   30-second quickstart.
2. `make demo` — pure-Python end-to-end run in under two seconds,
   writes a real `session-report.md`.
3. `cat data/demo/session-report.md` — see the engineering output.
4. `make serve` + open `http://localhost:8000/dashboard` — exercise
   the six tabs (Live / Analysis / Report / CAN / Strategy / Health).
5. `curl http://localhost:8000/status | jq .` — confirm every stage
   is reporting alive.
6. `make test` — 184 tests in ~10 seconds.

## Mapping to industry roles

| Role you're applying for | What to look at first |
|---|---|
| Race engineering / strategy | `analytics/`, `docs/stage-3.md`, `docs/stage-5b.md` — sectors, lap delta, consistency, pit strategy |
| Backend / data engineering  | `backend/database/`, `pipelines/`, `docs/stage-4.md` — repository abstraction, TimescaleDB schema, Airflow DAGs |
| Embedded / autonomy         | `backend/can/`, `docs/stage-5a.md`, `docs/stage-5c.md` — DBC decode, watchdog, fail-safe, `/health/inject` |
| ML / predictive            | `analytics/predictive/`, `docs/stage-5b.md` — feature engineering, four predictors, strategy simulator |
| Real-time systems / WS      | `backend/websocket/`, `backend/health/` — async broadcaster, ConnectionManager, dead-client eviction |
