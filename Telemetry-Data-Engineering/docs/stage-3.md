# Stage 3 — Telemetry Analytics Engine

This stage turns the raw stream into **engineering insight**: lap-level
metrics, sector breakdowns, driver consistency, tire degradation, and
both batch + live anomaly detection — wrapped into a session report
and surfaced through REST, a Grafana board, an in-browser Analysis
tab, and a `/ws/anomalies` live feed.

## What's new

| Module | What it produces |
| --- | --- |
| `analytics/lap_analysis/lap_summary.py`     | Per-lap metrics, sectors, fastest & **theoretical optimal** lap, lap comparisons |
| `analytics/driver/consistency.py`           | Lap-time σ (population formula), throttle/brake jerk, 0-100 consistency score |
| `analytics/tire_analysis/degradation.py`    | Least-squares lap-time + temp drift fit, plain-English "fresh / in-window / degrading / cliff" verdict |
| `analytics/anomaly_detection/detector.py`   | Bounds checks + rolling z-score spike detector (live + batch) |
| `analytics/reports/session_report.py`       | Bundles everything into a SessionReport with JSON + markdown rendering |

## REST surface

```
GET /sessions/{sid}/analytics/laps?sectors=3   → SessionLapAnalysis
GET /sessions/{sid}/analytics/consistency      → DriverConsistency
GET /sessions/{sid}/analytics/tire             → TireDegradation
GET /sessions/{sid}/analytics/anomalies        → Anomaly list (?z_threshold, ?window)
GET /sessions/{sid}/analytics/compare?a=N&b=M  → LapComparison
GET /sessions/{sid}/report                     → SessionReport (JSON)
GET /sessions/{sid}/report.md                  → SessionReport (markdown)
GET /live/anomalies                            → most-recent live anomalies
WS  /ws/anomalies                              → live anomaly stream
```

## Driver-consistency formula

Lap-time σ uses the textbook population standard deviation called out in
the brief:

  σ = sqrt( (1/N) · Σ (xᵢ − μ)² )

We use N (not N-1) — every lap is recorded, there's no sampling.

The 0-100 score blends σ-coefficient-of-variation with average throttle
and brake `|d/dt|`. Targets currently hard-coded against the synthetic
generator; Stage 8 will replace them with a learnt baseline.

## Anomaly detection

Two checks, both running per-sample:

1. **Hard bounds** — physical envelopes for every channel
   (negative speed, RPM > 20k, throttle outside [0,1], …). The
   "RPM suddenly jumps → drivetrain issue" example from the brief
   triggers here for any value above 20k.

2. **Rolling z-score** — for each numeric channel (excluding driver
   inputs, which are *meant* to jump), we keep a window of the last 20
   values. A sample is flagged if `|x − μ| > 6σ` and σ > 1e-6. Window
   size and threshold are tunable via query params on the REST
   endpoint.

Live anomalies are broadcast on `/ws/anomalies` and surfaced
inline on the dashboard's Live tab.

## Dashboards

The in-browser dashboard at `/dashboard` now has **three tabs**:

- **Live** — Stage-2 charts + live anomaly feed
- **Analysis** — Stage-3 KPIs, lap-time chart with drop-off fit,
  sector table (per-lap, sector-bests highlighted), peak-tire-temp
  chart, lap-vs-lap comparison, batch anomaly table
- **Report** — the markdown session report, rendered in-page,
  downloadable as `.md`

A new Grafana dashboard **"Telemetry — Analytics (Stage 3)"** is
auto-provisioned alongside the live one. It uses SQL aggregations
straight against the SQLite store (no Python in the loop), so it
remains the right place to look at multi-session history.

## Tests

```
pytest                                          # 63 tests
pytest tests/test_lap_summary.py -v
pytest tests/test_consistency.py -v
pytest tests/test_tire_degradation.py -v
pytest tests/test_anomaly_detection.py -v
pytest tests/test_session_report.py -v
pytest tests/test_analytics_api.py -v
```

## Why these choices

- **No `numpy` for analytics** — pure-Python suffices at Stage 3 sizes
  (≤ a few thousand laps), and keeps the dependency surface minimal.
  Stage 6 (`pipelines/processing/`) is where Polars + DuckDB show up.
- **Standard-deviation, not absolute spread** — race engineers grade
  consistency by σ because a single noisy out-lap shouldn't dominate.
- **Drop-off fit + verdict** — a slope number is what engineers
  actually act on; the verdict is the chip the strategist reads first.
- **Z-score on a rolling window**, not a global mean — a slow trend
  (warming tires, draining battery) shouldn't fire spike alerts; only
  sudden jumps relative to the local context should.
