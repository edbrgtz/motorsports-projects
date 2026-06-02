# Stage 6 — Capstone: Integration + Portfolio Packaging

Stages 1–5 each delivered a runnable piece of the platform. Stage 6 is
the integration pass: one entrypoint, one master document, one
end-to-end demo, one unified health rollup. No new modelling, no new
WebSocket channels — the point is that the platform already works,
and Stage 6 makes that visible from a single command.

## Deliverables

| File | Purpose |
|---|---|
| `backend/api/status_routes.py` | `/status` — one JSON view of every stage's state |
| `backend/demo.py`              | `python -m backend.demo` — full pipeline without the server |
| `Makefile`                     | `make demo / test / serve / docker-up / status / …` |
| `README.md` (rewritten)        | master entry point: quickstart, architecture diagram, capability table, env vars |
| `docs/architecture.md`         | unified system diagram + data model + failure-modes table |
| `docs/portfolio.md`            | "why this is portfolio-worthy" framing |
| `docs/stage-6.md` (this file)  | what Stage 6 actually shipped |
| `tests/test_status_endpoint.py`| integration tests for `/status` |
| `tests/test_demo_cli.py`       | smoke test for the demo entrypoint |

## /status — one call to know the platform is alive

```bash
curl -s http://localhost:8000/status | jq .
```

```json
{
  "status": "ok",
  "platform": {
    "telemetry_stream": { "samples_streamed": 1083, "stream_running": true, … },
    "data_pipeline":    { "session_count": 1, "latest_pipeline_run": {…} },
    "can_bus":          { "enabled": true, "running": true, "frames_in": 4218, … },
    "predictive_models":{ "available": true, "model_bundles": ["live"] },
    "health_supervisor":{ "supervisor_ticking": true, "fail_safe": false,
                          "active_alerts": [], "watchdog_restarts": 0 }
  }
}
```

`status == "ok"` iff the broadcaster is running, the supervisor has
ticked, and no critical rules are firing. One green/red bit you can
wire into an external monitor or a deployment check.

## `python -m backend.demo` — every stage, no server

```bash
$ make demo
============================================================
Stage-6 demo complete in 1.36s
============================================================
  samples generated: 1500
  samples stored:    1500
  pipeline:          status=ok laps=5 events=23
  report:            data/demo/session-report.md
  predictive:        lap_time R²=0.842, tire slope=0.045s/lap
  strategy:          pit=   8 (425.2s total)
                     energy=balanced (425.2s)
============================================================
Next steps:
  - read the report: cat data/demo/session-report.md
  - boot the server: python -m backend --db sqlite:///data/demo/demo.db
  - hit:             curl http://localhost:8000/status
```

The script exercises:

1. `synthetic_stream` — generator
2. `SqliteStore.append_many` — bulk ingest
3. `run_pipeline_from_repo` — cleaning + lap_metrics + events
4. `build_session_report` + `render_markdown` — analytics → markdown
5. `PredictorBundle.fit` + `.save` — Stage 5B training
6. `run_strategy` — pit + energy plan
7. Writes a real artefact set under `data/demo/`

Useful for CI: `make demo-json` emits the same artefact dict as JSON.

## Makefile

```
make help               # menu
make install            # pip install -r requirements.txt
make test               # full pytest suite
make demo               # end-to-end CLI
make serve              # python -m backend (local FastAPI)
make docker-up          # full stack via docker-compose
make docker-down
make status             # curl /status against a running server
make ingest-example     # POST a CSV to the running server
make train-example      # POST /predictive/train
make clean              # rm demo artefacts + pycaches
```

## README rewrite

The top-level README is now the master entry point for three
audiences:

  - **Recruiters / portfolio readers** — capability table, "why this
    is portfolio-worthy" section, screenshots-style endpoint list
  - **Race engineers / Formula Student leads** — what's covered, what
    the architecture looks like, where the engineering claims are
  - **Developers** — quickstart, env-var matrix, directory layout,
    stage-by-stage deep-link table

The per-stage runbooks (`docs/stage-2.md` through `docs/stage-5c.md`)
remain authoritative — README hands you off to them.

## Why no new functionality

The brief's advice section is unusually direct:

> Your edge will NOT come from:
>   - fancy UI
>   - complicated ML
>
> Your edge comes from:
>   - clean architecture
>   - real-time streaming
>   - engineering-grade telemetry analysis
>   - strong documentation
>   - scalable backend systems

Stage 6 reads that as a brief to **stop building** and start making
the existing platform legible. The integration endpoint, the demo
CLI, the Makefile, and the rewritten README are the bare minimum to
let someone evaluate the platform in under five minutes — which is
the bar a recruiter, race engineer, or driverless TL actually applies.
