# Motorsport Projects

Two sibling motorsport-software projects, sharing the same domain (lap
telemetry, sector analysis, driver inputs) but solving different
problems.

| Project | Theme |
|---|---|
| [`Lap Time Simulator/`](./Lap%20Time%20Simulator) | Physics — what *should* happen on a lap. QSS solver, tire model, racing-line optimization. Output: an optimal lap. |
| [`Telemetry-Data-Engineering/`](./Telemetry-Data-Engineering) | Engineering — moving *real* data around. FastAPI + WebSocket platform with CAN bus integration, predictive analytics, autonomous health monitoring, six-tab live dashboard. Output: a live + historical telemetry platform with 194 passing tests. |

Each project has its own runbook in its `README.md`. The two are
independent — clone whichever you want to look at.
