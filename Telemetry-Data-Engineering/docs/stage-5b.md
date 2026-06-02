# Stage 5B — Predictive Analytics

ML over the data the platform's been producing since Stage 1: lap-time
prediction, tire life remaining, battery depletion forecast,
overheating risk, plus a small strategy simulator that uses them all
together to rank pit-stop and energy-deploy plans.

## Predictors

Four named predictors, all under `analytics/predictive/models.py`,
all with the same interface (`fit` / `predict` / `save` / `load`):

| Predictor | Method (trained) | Method (fallback) | Output |
|---|---|---|---|
| `LapTimePredictor`         | Ridge on FEATURE_COLS  | last lap + degradation term | `next lap time (s)` |
| `TireLifePredictor`        | linear lap-time-vs-lap fit | gap-to-best heuristic | `laps until 1.5s drop-off` |
| `BatteryDepletionPredictor`| linear SoC-vs-lap fit | best-case (no drain measured) | `laps until SoC ≤ 5%` |
| `OverheatingPredictor`     | Ridge on FEATURE_COLS  | small upward drift | `next peak tire °C` + risk |

Every `predict()` call returns a typed `Prediction(value, unit,
confidence, method, inputs, notes)` so the dashboard can show *how*
the platform arrived at the number — Ridge with R² 0.72, or a small-
data fallback with 30 % confidence.

### Features (`analytics/predictive/features.py`)

Per-complete-lap row, 15 columns: lap, current lap_time, avg/max
speed, full-throttle % / braking %, max RPM, throttle/brake mean,
max tire temp, avg battery SoC, ambient temp (configurable),
lap-time delta vs session best, battery used (1 − SoC), and a coarse
kinetic-energy proxy.

`build_training_set(laps)` shifts targets by one lap so each row
predicts the *next* lap.

## Strategy simulator (`analytics/predictive/strategy.py`)

Two parallel sweeps using the trained predictors:

- **Pit strategy** — try `no stop` + each lap in the horizon as the
  candidate pit lap. A pit costs `pit_loss_s` (default 22 s, the
  industry-standard pit-lane delta) but resets tire-induced drop-off
  to zero on the next lap. Pick the candidate with the lowest total
  time.
- **Energy strategy** — three pre-defined modes (`conserve`,
  `balanced`, `attack`) modify the feature row before prediction.
  Score on total time + battery-bust flag (going below `soc_min` in
  the horizon). The cheapest plan that doesn't bust the battery wins.

Both sweeps are deterministic: same inputs ⇒ same recommendation,
which is what a race engineer wants when calling a strategy decision
in real time.

## REST surface

| Method | Path | Effect |
|---|---|---|
| `GET`  | `/sessions/{sid}/predict/lap-time`     | next lap (s) |
| `GET`  | `/sessions/{sid}/predict/tire-life`    | laps until cliff |
| `GET`  | `/sessions/{sid}/predict/battery`      | laps until SoC floor |
| `GET`  | `/sessions/{sid}/predict/overheating`  | next peak temp + risk |
| `GET`  | `/sessions/{sid}/predict/all`          | all four |
| `GET`  | `/sessions/{sid}/strategy/pit?horizon=&pit_loss_s=&soc_min=` | ranked pit + energy plans |
| `POST` | `/predictive/train?session_id=&save_dir=` | persist a trained bundle |
| `GET`  | `/predictive/models`                   | list on-disk model dirs |

The `predict/*` endpoints train a fresh bundle on every call —
pandas+sklearn on a few thousand laps takes single-digit
milliseconds, and it means the dashboard always reflects the latest
data without a Train button. `POST /predictive/train` is the path for
the nightly Airflow batch (Stage 4) when you want warm joblib files
on disk.

## Dashboard — Strategy tab

A fifth browser tab:

- Session picker + horizon + pit-loss inputs.
- Four KPIs at the top: next lap, tire life laps, battery laps, next
  peak temp + risk chip — each annotated with the model used and the
  confidence.
- Pit-strategy table ranked by total time, with Δ vs best.
- Energy-strategy table comparing all three modes with final SoC +
  battery-busted flag.
- Per-lap projection of the best pit plan.
- Raw model trace (which method fired for each predictor, with notes).

## Configuration

| Env var | Default | Effect |
|---|---|---|
| `TELEMETRY_MODELS_DIR` | `data/models` | where `/predictive/train` persists joblib bundles |

## Tests

```
pytest tests/test_predictive_features.py
pytest tests/test_predictive_models.py
pytest tests/test_predictive_strategy.py
pytest tests/test_predictive_api.py
```

## Why these choices

- **Ridge** for the lap-time + overheating regressors. The features
  are highly collinear (max_speed ↔ avg_speed, throttle %s ↔ lap
  time), so plain OLS overshoots — Ridge with α=1 is the
  textbook fix and uses no validation data.
- **Linear fits** for tire life + battery depletion. Both signals
  are monotone over a stint; a trendline gives the same answer as a
  fancier model at the data sizes a single session produces.
- **Fallbacks with confidence** instead of "model not trained" 500s.
  The dashboard needs *some* answer in the first few laps of a
  session — the heuristics return reasonable numbers, and the
  confidence pill makes clear the model hasn't kicked in yet.
- **Deterministic strategy sweep** over a small candidate set. A
  Monte Carlo would be impressive but unactionable: race engineers
  need to *explain* a strategy call, not run a stochastic optimiser.
- **Persistence via joblib** matches scikit-learn's recommendation,
  keeps the pipeline (scaler + Ridge) intact, and makes the on-disk
  format trivially loadable from any Python process (Airflow nightly
  re-train, batch backfills, etc.).
