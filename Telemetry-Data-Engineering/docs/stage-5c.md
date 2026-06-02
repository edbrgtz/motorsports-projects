# Stage 5C — Autonomous Telemetry Monitoring

The platform now watches *itself* the same way it watches the car.
Built specifically for the kind of operational checks a Formula
Student Driverless team needs to keep an autonomy stack honest:
camera latency, dropped packets, sensor failures, CPU load, GPU
temperature — plus the platform-internal counters the previous
stages produced.

## Architecture

```
   ┌──────────────┐
   │ HealthMetrics│  psutil + nvidia-smi
   │  .snapshot() │  + broadcaster.* + CAN router stats
   └─────┬────────┘  + external inject() (camera, sensors)
         │
         ▼  HealthSnapshot
   ┌──────────────┐
   │ RuleEngine   │  declarative HealthRule list
   │ (hysteresis) │  fire_after / clear_after / cooldown_s
   └─────┬────────┘
         │  RuleTransition[]
         ▼
   ┌──────────────┐                ┌─────────────────────────┐
   │ AlertManager │──────────────▶│  Sinks                  │
   │  (history,   │                │   LogSink               │
   │   active)    │                │   FileSink (JSONL)      │
   └─────┬────────┘                │   WebhookSink (POST)    │
         │                          │   WebSocketSink → ws    │
         │                          │   CallbackSink          │
         │                          └─────────────────────────┘
         ▼
   ┌──────────────┐
   │ Watchdog     │ restart broadcaster on stall;
   │ (fail-safe)  │ raise fail_safe on critical or
   └──────────────┘ restart-budget exhaustion
            │
            └──→ /ws/health (snapshot per tick + fail-safe events)
            └──→ /ws/alerts (FIRING / RESOLVED per rule)
```

Everything is driven by the `HealthSupervisor` periodic task wired
into the FastAPI app's lifespan.

## Default rules

| Rule id | Severity | Predicate | Message |
|---|---|---|---|
| `cpu_high`               | warn  | `cpu_pct > 90`        | CPU at {cpu_pct}% (>90%) |
| `gpu_warm`               | warn  | `gpu_temp_c > 80`     | GPU {gpu_temp_c}°C (>80°C) |
| `gpu_critical`           | crit  | `gpu_temp_c > 90`     | GPU CRITICAL — throttle |
| `camera_latency_warn`    | warn  | `camera_latency_ms > 100` | Camera latency …(>100 ms) |
| `camera_latency_critical`| crit  | `camera_latency_ms > 250` | Driverless cannot rely on perception |
| `sensor_failures`        | crit  | `sensor_failures > 0` | N sensor failures |
| `dropped_packets`        | warn  | `dropped_packets > 0` | dropped packets observed |
| `stream_stalled`         | crit  | `last_sample_age_s > 2` | No sample for {…}s |
| `can_decode_error_rate`  | warn  | err rate > 1 %        | CAN decode rate exceeded |
| `memory_high`            | warn  | `memory_pct > 95`     | Memory {…}% (>95%) |

Hysteresis defaults: fire after **2** consecutive over-threshold
ticks, resolve after **3** consecutive under-threshold ticks,
**10 s** cooldown before the same rule can fire again. Per-rule
overrides allowed.

`backend/health/rules.py` exports `default_rules()` and `register()`
so an operator can add custom rules in user code without changing the
platform.

## Watchdog + fail-safe

`Watchdog.tick(last_sample_age_s, active_alerts)` runs every
supervisor tick. Behaviour:

- If stream age ≥ `restart_after_s` (default 5 s) and we haven't
  exhausted `max_restarts` (default 3): stop + start the broadcaster.
- Cooldown `cooldown_between_restarts_s` (default 30 s) between
  attempts.
- Flip `fail_safe = True` when **any CRITICAL alert is active** OR
  the restart budget is exhausted.
- Broadcast the new state on `/ws/health` so the dashboard banner
  flips immediately.

`POST /health/watchdog/reset` clears the counter and the flag —
operator-driven recovery after a real fault has been mitigated.

## REST + WebSocket surface

| Method | Path | Effect |
|---|---|---|
| `GET`  | `/health/metrics`        | latest HealthSnapshot |
| `GET`  | `/health/rules`          | registered rules + per-rule state |
| `GET`  | `/health/alerts?limit=`  | recent alert history |
| `GET`  | `/health/alerts/active`  | currently FIRING alerts |
| `GET`  | `/health/state`          | watchdog state |
| `POST` | `/health/inject`         | push external metrics (camera, sensors) |
| `POST` | `/health/watchdog/reset` | clear restart counter + fail-safe flag |
| `WS`   | `/ws/alerts`             | live FIRING / RESOLVED events |
| `WS`   | `/ws/health`             | HealthSnapshot per tick + fail-safe transitions |

The Stage-2 `GET /health` liveness probe is preserved untouched.

## Configuration

| Env var | Default | Effect |
|---|---|---|
| `HEALTH_TICK_S`        | `1.0`  | supervisor period |
| `HEALTH_ALERT_LOG`     | unset  | append every alert as JSONL to this path (FileSink) |
| `HEALTH_ALERT_WEBHOOK` | unset  | POST every alert to this URL (WebhookSink) |

## Dashboard — Health tab

A sixth browser tab plus a session-wide fail-safe banner:

- 8-KPI row: camera latency, dropped packets, sensor failures, CPU %,
  GPU temp, stream Hz, WS client counts, fail-safe state
- **Active alerts** table — newest first, severity-coloured
- **Health rules** table — declared severity, threshold, current
  firing state (with consecutive-tick counters)
- **Alert feed** — live `/ws/alerts` stream, newest first, 60 items
- **Watchdog** JSON dump
- Three injection buttons exercising the brief's autonomy rules
  without real hardware:
    - **Inject 150 ms camera latency** → fires `camera_latency_warn`
    - **Inject sensor failure** → fires `sensor_failures` (critical)
    - **Clear injections** → returns to clean state
- **Reset watchdog** button

When any critical rule is firing, the dashboard's top banner flashes
red with the offending rule id.

## Tests

```
pytest tests/test_health_rules.py    # 9 tests
pytest tests/test_health_alerts.py   # 7 tests
pytest tests/test_health_watchdog.py # 6 tests
pytest tests/test_health_api.py      # 6 tests
```

## Why these choices

- **Declarative rules with hysteresis.** Anyone who's owned a
  monitoring system knows the failure mode of a naive
  threshold-and-fire system: alert storms when a metric noses across
  the line. Fire/clear counters + per-rule cooldown are the smallest
  fix that handles that.
- **External metric injection.** A real autonomy stack doesn't live
  in this Python process — the camera + sensor signals come over
  shared memory, ROS, or a separate microservice. `POST
  /health/inject` is a deliberately tiny interface for that other
  process to push numbers in. Same path tests use to exercise the
  rules.
- **Watchdog scoped to "restart the broadcaster".** That's the one
  component the supervisor can safely cycle. Anything else is a
  human's job — but the alert table tells them what to look at.
- **Fail-safe over WebSocket.** Other consumers of the platform's
  health channel (a separate autonomy node listening over WS, a CI
  monitor, etc.) get the same shutdown signal as the browser banner.
- **Sinks are pluggable + fault-tolerant.** A flaky webhook can't
  take down the supervisor; every sink runs in a `gather(...,
  return_exceptions=True)`.
