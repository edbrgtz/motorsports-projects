# Lap Time Simulator

A motorsport-focused, point-mass **quasi-steady-state (QSS)** lap time
simulator written in Python. Given a track layout (distance + curvature) and a
vehicle model, it predicts the maximum speed the car can carry through every
point on the lap, the resulting lap time, and produces engineering plots.

Now ships with a FastF1 loader so you can drive the simulator with **real F1
telemetry** and validate against the actual on-board speed trace.

## Project structure

| File / Folder              | Purpose                                       |
| -------------------------- | --------------------------------------------- |
| `main.py`                  | Runs the QSS simulation + plots               |
| `physics.py`               | Vehicle model: aero, tire load sens., engine  |
| `track.py`                 | Loads & resamples track CSV onto a grid       |
| `visualization.py`         | Speed trace, track map, G-G diagram           |
| `fastf1_loader.py`         | Pulls F1 telemetry → CSV inputs               |
| `requirements.txt`         | Python dependencies                           |
| `data/track_layout.csv`    | Track geometry (distance, curvature)          |
| `data/reference_lap.csv`   | Optional: real telemetry (X, Y, speed)        |
| `plots/`                   | Generated PNGs                                |
| `docs/project_notes.md`    | Engineering notes & model assumptions         |

## How the solver works

1. **Cornering limit.** At every point on the track, compute the max steady
   speed where lateral grip equals required centripetal force, including
   downforce and load-sensitive `mu`:
   `mu(N) * (m*g + 0.5*rho*Cl*A*v^2) = m * v^2 * kappa`.
2. **Forward pass.** Starting from each apex, accelerate using the friction
   ellipse (any grip not used cornering is available for traction). Driving
   force comes from a torque curve through gearbox + final drive — the gear
   that maximizes wheel force at the current speed is selected.
3. **Backward pass.** Brake into each apex, again on the friction ellipse;
   drag helps the car slow down.
4. **Combine.** `v(s) = min(v_forward, v_backward)`. Lap time
   = `sum(ds / v(s))`.

## Quick start (synthetic track)

```bash
pip install -r requirements.txt
python main.py
```

You should see something like:

```
Track   : Track  (3000 m)
Vehicle : Generic GT3  (1300 kg, ~483 hp peak)
Lap time: 68.001 s
Speed   : min   75.4 | avg  170.5 | max  342.0  km/h
Saved   : plots/speed_graph.png
Saved   : plots/gg_diagram.png
```

## Using FastF1 (real F1 telemetry)

```bash
pip install fastf1 scipy
python fastf1_loader.py --year 2024 --gp Monza --session Q --driver VER
python main.py
```

The loader does three things:

1. Downloads the session via FastF1 (cached under `fastf1_cache/`).
2. Picks the chosen driver's fastest lap, takes its X/Y position samples, and
   derives **curvature from heading**: `kappa ≈ d(arctan2(dy,dx)) / ds`.
   Smoothed with a Savitzky–Golay filter to remove GPS noise.
3. Writes:
   - `data/track_layout.csv` — the simulator's input.
   - `data/reference_lap.csv` — distance, X, Y, real speed for plotting.

When `reference_lap.csv` exists, `main.py` automatically:

- overlays the real speed trace on the simulated one,
- draws the racing line as a track map colored by simulated speed,
- writes a G-G diagram (lateral vs longitudinal g, colored by speed).

### Useful sessions to try

```bash
python fastf1_loader.py --year 2024 --gp Monaco   --session Q --driver LEC
python fastf1_loader.py --year 2024 --gp "Spa"    --session Q --driver HAM
python fastf1_loader.py --year 2023 --gp Suzuka   --session Q --driver VER
```

Drivers are 3-letter codes (VER, HAM, LEC, NOR, ...). Sessions: `FP1`/`FP2`/
`FP3`/`Q`/`Sprint`/`R`.

## Adding your own track manually

`data/track_layout.csv`:

| Column          | Meaning                                   |
| --------------- | ----------------------------------------- |
| `distance_m`    | Cumulative distance from start, meters    |
| `curvature_1pm` | 1 / corner_radius. Use 0 on straights.    |

## Tuning the vehicle

Edit `physics.py` `Vehicle` defaults, or build one inline:

```python
from physics import Vehicle, Engine, Drivetrain
f1 = Vehicle(
    name="F1-ish",
    mass=800, cd_a=1.20, cl_a=5.5,
    mu0=1.80, load_sens_exp=0.12,
    engine=Engine(
        rpm=[5000, 7000, 9000, 10500, 12000, 13500, 15000],
        power=[200e3, 350e3, 520e3, 650e3, 730e3, 770e3, 760e3],
        rpm_redline=15_000, rpm_idle=5_000,
    ),
    drivetrain=Drivetrain(
        gear_ratios=[2.9, 2.2, 1.75, 1.45, 1.22, 1.05, 0.92, 0.82],
        final_drive=4.1, tire_radius_m=0.36,
    ),
    v_max=100.0,
)
```

## Forward/backward solver (Milestone 2)

The simulator runs two passes and classifies every meter of the lap by which
limit is binding:

| Phase    | Meaning                                              |
| -------- | ---------------------------------------------------- |
| `ACCEL`  | Forward pass — engine + grip - drag is the limit     |
| `BRAKE`  | Backward pass wins — braking into the next corner    |
| `CORNER` | Lateral grip is fully used, can't go faster or slower|
| `TOPSPD` | At the `v_max` mechanical/aero clamp                 |

This gives "realistic braking" two ways:

1. **Plot.** `speed_graph.png` shades sim brake zones in red and shows the
   real (FastF1) brake pedal as a black band along the bottom. They should
   align in *both* position and length.
2. **Metric.** `validate.py` reports the Jaccard overlap between sim and real
   brake masks plus per-corner brake distance and Δ-brake-point (where the
   sim brakes vs where the driver did).

Current Monza calibration: sim braking = 9.3% of lap, real = 10.2%,
Jaccard = 0.53 — the sim brakes ~30-50 m late because the car is currently
~4.8% optimistic on lap time. Reducing that gap automatically pushes the
brake markers back too.

## Plots produced

- **`plots/speed_graph.png`** — speed (km/h) vs distance, with curvature
  underneath; FastF1 reference overlaid as a dashed line, sim brake zones
  shaded red, real brake-on periods drawn as a black band along the bottom.
- **`plots/track_map.png`** — actual racing line in X/Y, colored by simulated
  speed. Only generated if a FastF1 reference lap exists.
- **`plots/gg_diagram.png`** — lateral vs longitudinal acceleration in g,
  colored by speed. The closer the points hug a circle, the closer the car
  runs to its grip envelope.
- **`plots/accel_trace.png`** — longitudinal g (green/red = throttle/brake)
  and lateral g vs distance.
- **`plots/powertrain_trace.png`** — RPM, gear, throttle % vs distance.
  Sim solid + FastF1 dashed overlay when reference lap is loaded. The
  diagnostic for the engine model: gear-shift points and RPM band should
  visually align with the driver's.
- **`plots/tire_curves.png`** — Pacejka diagnostics. Left: F_y vs slip angle
  at 5 vertical loads (the classic peak + saturation shape). Right: peak mu
  vs vertical load — the load-sensitivity curve. Adjust `Tire.mu_peak`,
  `n_ref`, and `load_sens_k1` to fit a real tire dataset.
- **`plots/combined_slip.png`** — friction circle (tire envelope) at typical
  lap downforce, with the sim's actual G-G operating points scattered on it.
  Points hugging the edge = tire-limited; points well inside = car has
  spare grip (power-limited or driver-style-limited in real life).
- **`plots/combined_slip_coupling.png`** — the "brake while turning eats
  cornering grip" plot. Left: F_y collapses as slip ratio κ grows from 0 to
  0.20. Right: achievable F_x/F_y locus, inscribed inside the pure-axis
  friction ellipse (dashed).
- **`plots/tire_window.png`** — 2×2 operating-point sensitivities. Pressure
  and temperature each have parabolic peaks; camber has a lateral/longitudinal
  trade. Red dot = current setpoint. Move it off optimum and the lap time
  goes up. This is where setup work lives.
- **`plots/wheel_loads.png`** — front (top) and rear (bottom) axle per-tire
  vertical loads vs distance. Inside tire (blue) drops to zero at corner
  apex = "inside-front lift" — the famous wheel-in-the-air F1 moment.
  Outside tire (red) doubles its static load during heavy cornering.
- **`plots/weight_transfer_brake.png`** — top-down schematic showing all four
  wheel loads at the lap's hardest braking instant. Tire-circle size and
  color scale with vertical load; arrows show the accel vector. The
  diagnostic for setup work: tune `cg_height`, `wheelbase`, `weight_dist_front`
  in `main.py::f1_2024()` and watch this image change.
- **`plots/lines_on_track.png`** *(M7)* — multiple candidate racing lines
  overlaid on the track. Reference (VER) dashed, optimized solid. Generated
  by `python3 optimize_line.py`.
- **`plots/velocity_heatmap.png`** *(M7)* — the optimized line drawn as a
  thick coloured stripe, hue = simulated speed. Apex points show up as the
  darkest sections.
- **`plots/dashboard.png`** *(M8)* — 6-panel race-engineer view of a single
  lap: speed, throttle/brake, gear, RPM, lateral g, longitudinal g. The
  "single pane the engineer stares at on the pit wall".
- **`plots/driver_comparison.png`** *(M8)* — 5-channel overlay of sim vs
  FastF1 reference (speed, throttle, brake, gear, RPM). Each panel reads
  like the dashboard above but with both traces on top.
- **`plots/sector_analysis.png`** *(M8)* — cumulative Δ-time vs distance,
  green-where-faster, red-where-slower, plus a per-sector bar chart. The
  single most useful plot for engineering a setup direction.

## Telemetry system (Milestone 8)

Every `python3 main.py` now exports `data/sim_telemetry.csv` containing all
nine standard channels (time, distance, speed, throttle, brake, gear, rpm,
lateral_g, longitudinal_g) plus optional X/Y position and per-corner wheel
loads. The CSV is round-trippable:

```bash
python3 main.py                              # runs sim, writes sim_telemetry.csv + all plots
python3 tele_replay.py                       # rebuilds dashboard.png from saved CSV
python3 tele_replay.py --compare data/reference_lap.csv  # + comparison + sector analysis
```

The `Telemetry` class also imports basic MoTeC CSV exports via
`telemetry.import_motec_csv(path)` — bring a real logged lap into the
analysis dashboard without touching the simulator.

```python
from telemetry import import_motec_csv, Telemetry
real = import_motec_csv("logs/my_qual_lap.csv", speed_units="kmh")
sim  = Telemetry.from_csv("data/sim_telemetry.csv")
print(f"Sim {sim.lap_time_s:.3f} vs MoTeC {real.lap_time_s:.3f} = {sim.lap_time_s - real.lap_time_s:+.3f} s")
```

## Racing-line optimization (Milestone 7)

`optimize_line.py` parameterizes the line as N spline control points (default
12) of perpendicular offset from VER's reference, in the range ±1.5 m. A
Powell minimizer searches for the offset profile that minimizes lap time,
with an L² penalty (`SMOOTHNESS_PENALTY`) discouraging large deviations.

```bash
python3 optimize_line.py --n-control 12 --max-iter 60 --limit-m 1.5
```

**Honest caveat.** The optimizer can chase numerical artifacts in the
curvature smoother — a slightly different sample distribution can make a
corner look "easier" than it really is. The smoothness penalty and tight
offset bounds keep this in check, but improvements under ~0.5 s should be
treated as suggestive rather than guaranteed. A truly robust racing-line
optimizer needs real track-edge data (which FastF1 doesn't provide) and a
collocation-based optimal control formulation. What we have here is the
*framework* — the parameterization, the optimizer, the visualizations.

## Driver model (Milestone 9)

`driver.Driver` adapts the perfect-AI QSS solver into something that looks
like a real human. Four knobs in [0, 1]:

```python
@dataclass(frozen=True)
class Driver:
    brake_efficiency:     float = 1.00   # fraction of available brake force used
    throttle_aggression:  float = 1.00   # fraction of available accel used
    cornering_aggression: float = 1.00   # fraction of corner-limit speed taken
    reaction_time_s:      float = 0.00   # metadata; folded into brake_efficiency
    consistency_sigma:    float = 0.00   # Monte Carlo jitter per parameter
```

Presets calibrated against VER's Monza lap (~80 s):

| Preset      | Lap time | Δ vs Optimal |
| ----------- | -------- | ------------- |
| Optimal AI  | 80.0 s   | —             |
| F1 Pro      | 81.3 s   | +1.3 s        |
| Quick Amateur | 85.7 s | +5.7 s        |
| Beginner    | 99.0 s   | +19.0 s       |

The integrator scales **drive force** and **brake force** (not net accel),
so a weaker driver reaches a lower terminal speed naturally — drag becomes
dominant before they can stand on it. Cornering speed is scaled directly.

**Clutch slip.** `Drivetrain.select_gear` now models a slipping clutch:
when the wheel-coupled RPM would be below idle, the engine sits at idle
and the clutch slips. Without this the integration could collapse to zero
at very low speeds (where no gear has a valid RPM). Real cars don't
collapse to zero, neither does the sim.

### Monte Carlo consistency

```bash
python3 monte_carlo.py --driver pro --n 200
```

Perturbs each driver knob by `consistency_sigma` per lap, runs N laps,
plots the lap-time histogram. For the F1 Pro preset (σ = 0.01) over 80 laps:

```
best   : 80.535 s  (perfect-lap)
mean   : 81.300 s
σ      : 0.255 s
```

A pro driver's lap-to-lap qualifying spread of ~0.3 s is realistic. Run
the same for Amateur/Beginner to see the consistency penalty.

## Real-time driving (Milestone 10)

`live_sim.py` opens a pygame window where you drive the calibrated F1 car
around Monza (or whatever line is in `data/reference_lap.csv`) using the
keyboard. Same `Vehicle` physics as the QSS solver, integrated forward in
real time at 60 Hz via a bicycle-model integrator in `realtime.py`.

```bash
pip install pygame   # one-time
python3 live_sim.py
```

**Controls**

| Key                 | Action                       |
| ------------------- | ---------------------------- |
| `W` / `↑`           | throttle                     |
| `S` / `↓`           | brake                        |
| `A` / `←`           | steer left                   |
| `D` / `→`           | steer right                  |
| `R`                 | reset to start               |
| `T`                 | toggle telemetry recording   |
| `TAB`               | toggle HUD overlay           |
| `ESC`               | quit                         |

**HUD**: speed (km/h), gear, RPM, throttle/brake/steer bars, live g-forces,
current lap time, last lap, best lap, on/off-track indicator, minimap.

**Lap timing**: a lap is registered when the car crosses the start line
moving forward. Each completed lap is auto-saved to
`data/live_lap_<timestamp>.csv` (a standard `Telemetry` CSV), so you can
replay your driving with `tele_replay.py` or compare against the QSS
optimal:

```bash
python3 tele_replay.py data/live_lap_<timestamp>.csv --compare data/reference_lap.csv
```

The integrator (`realtime.RealTimeCar`) reuses the same `Vehicle` physics
as the QSS solver — friction circle, downforce, gearbox, weight transfer
all apply. The bicycle model maps steering input to a desired curvature,
then clamps the combined (lateral + longitudinal) demand to the friction
ellipse exactly the same way `simulate()` does.

**Performance**: 5 sim-seconds of integration runs in ~10 ms on a 2024
MacBook, so the 60 Hz loop has ~99% headroom for rendering — even with
the full HUD and minimap the sim runs at locked 60 FPS.

## Testing

Three layers — run all three when you change physics:

### 1. Unit tests (fast, deterministic)

```bash
pip install pytest
python -m pytest tests/ -v
```

104 tests cover:

- **Physics formulas**: drag is quadratic in v, cornering speed matches
  `sqrt(mu * g * R)`, friction ellipse gives zero longitudinal grip when
  pinned at lateral limit, engine clamps at redline/idle, gearbox selects
  the highest-force gear in range.
- **Track loader**: uniform resampling, monotonic distance check, sign
  stripping on curvature.
- **Simulator**: lap time scales with length, more grip → faster lap,
  constant-radius corner converges to the analytical limit, terminal speed
  satisfies `F_drive = F_drag`.
- **Phase classifier**: braking precedes corners, cornering inside corners,
  acceleration after corners, top-speed phase on long straights, every
  meter classified.
- **Powertrain**: F=T·G/r formula match, RPM never above redline, upshifts
  exist when accelerating out of a corner, throttle is zero during braking,
  throttle stays in [0,1].
- **Tire model (Pacejka)**: mu equals mu_peak at reference load, mu drops
  monotonically with load, Magic Formula is odd in slip angle, saturates
  past peak slip, peak force equals mu(F_z)·F_z, Vehicle auto-builds Tire
  from legacy args.
- **Tire advanced**: longitudinal MF peaks around κ=0.10, combined slip
  reduces lateral force when slip ratio is added, friction envelope is
  respected under combined demand, defaults are no-op, pressure/temperature
  falloff is parabolic and symmetric, camber has lateral/longitudinal trade.
- **Weight transfer**: no-accel-no-transfer, total load conserved, braking
  shifts to front, accel shifts to rear, lateral shifts to outside, ΔW =
  m·a·h/L matches formula, higher CG → more transfer, transfer reduces
  total grip via concave mu(N), inside tire can lift but loads never go
  negative.
- **Racing line**: Line.from_xy recovers distance and 1/R curvature for a
  perfect circle, zero offset is identity, constant inward offset shrinks
  the circle, spline control points produce closed (start=end) offsets,
  curvature on a straight line is zero.
- **Telemetry**: CSV round-trip preserves all channels (including X/Y and
  wheel loads), sector times sum to lap time, constant-speed lap gives equal
  sector times, Δ-time is zero for identical telemetries and positive for
  the slower one, MoTeC importer maps standard channels and converts km/h.
- **Driver model**: Optimal driver matches no-driver baseline, lap-time
  ordering Optimal < Pro < Amateur < Beginner, lower brake_efficiency =
  slower lap, lower throttle_aggression = lower terminal speed, lower
  cornering_aggression = slower at apex, perturbed() with σ=0 is identity,
  σ>0 produces jitter, jittered values stay in [0, 1.05].
- **Real-time integrator**: out-of-range inputs clamp safely, car at rest
  with no input stays at rest, throttle accelerates from rest, brake
  decelerates a moving car, drag bleeds speed when coasting, steering at
  zero speed does nothing, steering at speed turns the car, position
  advances along the heading direction, polyline distance helpers detect
  on/off-track correctly.
- **Curvature derivation**: zero on straight lines, `1/R` on perfect circles.

If you change `physics.py`, run pytest before anything else.

### 2. Manual sanity check (eyeball the plots)

```bash
python main.py
open plots/
```

Look for these signals in `plots/speed_graph.png`:

- Solid red line never above the dashed FastF1 reference on straights →
  power/drag in the right zone.
- Solid red drops in the right *places* on corners → curvature derived
  correctly.
- Brake-on points roughly align between sim and real → braking model OK.

### 3. Calibration against a real lap

After pulling a session with `fastf1_loader.py`:

```bash
python validate.py
```

Reports lap-time delta, max/min/RMS speed delta, and per-sector RMS.
Use the per-sector breakdown to localise tuning:

- High RMS in S1 (long straights) → adjust `cd_a` or peak engine power.
- High RMS in S2/S3 (technical sections) → adjust `mu0`, `cl_a`,
  `load_sens_exp`, or `brake_force_max`.

Target a sub-2% lap-time delta and sub-15 km/h sector RMS before believing
any setup-sweep result.

## Roadmap

- [x] Tire load sensitivity
- [x] Engine torque curve + gearbox (replaces constant-power)
- [x] FastF1 telemetry loader + sim/real overlay
- [x] Pytest suite + validation script vs FastF1
- [x] Phase classifier + brake-zone validation (Milestone 2)
- [x] RPM / gear / throttle trace + FastF1 overlay (Milestone 3)
- [x] Pacejka tire model + load-sensitivity curves (Milestone 5)
- [x] Slip-ratio longitudinal MF, combined slip, pressure/temp/camber knobs
- [x] Weight transfer (longitudinal + lateral, CG height, wheel loads) — M6
- [x] Racing-line parameterization, spline offsets, optimizer scaffold — M7
- [x] Telemetry export/replay + dashboard + driver comparison + sector chart — M8
- [x] Driver model (skill knobs, presets, Monte Carlo consistency) — M9
- [x] Real-time pygame driving sim with HUD + telemetry export — M10
- [ ] Game controller / steering-wheel support (pygame.joystick)
- [ ] 3D / OpenGL rendering
- [ ] Per-axle front/rear grip split with anti-roll bar balance
- [ ] Track-boundary data + optimal-control collocation for a real racing line
- [ ] Real MoTeC test fixture (we have an importer but no real file to validate against)
- [ ] ML driver: imitation learning from FastF1 to fit driver knobs, or RL agent for racecraft
- [ ] Thermal model (heat generation + decay so tires warm up over a stint)
- [ ] Elevation & banking
- [ ] Setup sweeps (ride height, wing angle, gearing)
- [ ] Sector splits and delta-time vs reference lap
- [ ] Tire thermal model
