# Engineering Notes

Working journal for the lap time simulator. Keep model assumptions,
simplifications, and validation experiments here so future-you (or a teammate)
can audit the math.

## 1. Model class: Quasi-Steady-State (QSS), point mass

The car is a single mass with no transient dynamics — at every point along the
track we assume it is in instantaneous force balance. This is a deliberate
simplification of the standard 7-DOF transient model used in pro motorsport.

**What QSS captures well**
- Cornering speed limited by tire grip + downforce
- Top speed limited by drag vs. power
- Braking distance limited by grip + drag
- Lap-time *sensitivities* to mass, power, drag, downforce, grip

**What QSS misses**
- Weight transfer (long. & lat.) — front/rear grip is treated as one bucket
- Tire thermal & wear effects
- Differential, traction control, ABS behavior
- Damper / suspension transients over kerbs and bumps
- Driver style (trail braking, throttle modulation)

Rule of thumb: QSS is usually within ±2–4% of a transient sim on smooth
permanent circuits, and a useful tool for setup sweeps and concept studies.

## 2. Coordinate system & sign conventions

- `s` = arc length along the racing line, monotonically increasing, meters.
- `kappa` = signed curvature (1/m). We take `abs(kappa)` because lap time is
  symmetric for a point-mass model. Keep sign in the CSV if you want it for
  visualization later.
- All forces in N, accelerations in m/s², speeds in m/s internally; km/h only
  for display.

## 3. Friction ellipse

We model combined grip as an ellipse (treated as a circle for simplicity:
longitudinal and lateral grip share the same `mu`):

```
(a_long / a_grip)^2 + (a_lat / a_grip)^2 <= 1
a_grip = mu * (m*g + downforce) / m
```

Spare grip available for accel/brake at speed `v` and curvature `kappa`:

```
a_lat = kappa * v^2
a_long_max = sqrt(a_grip^2 - a_lat^2)
```

## 4. Cornering speed derivation

Lateral force balance with downforce:

```
mu * (m*g + 0.5 * rho * Cl*A * v^2) = m * v^2 * kappa
=> v^2 = mu * m * g / (m * kappa - 0.5 * mu * rho * Cl*A)
```

If the denominator is ≤ 0, downforce alone would let the car corner
arbitrarily fast — clamp to `v_max` (mechanical/aero top-speed limit).

## 5. Forward / backward pass

Standard QSS solver. With ds constant:

```
v_fwd[i+1] = min(  sqrt(v_fwd[i]^2 + 2 * a(v_fwd[i], k[i]) * ds),  v_corner[i+1] )
v_bwd[i]   = min(  sqrt(v_bwd[i+1]^2 + 2 * d(v_bwd[i+1], k[i+1]) * ds),  v_corner[i] )
v(s)       = min( v_fwd, v_bwd )
lap_time   = sum( ds / v(s) )
```

We keep `ds = 1.0 m` by default — small enough to resolve corners on most
tracks, fast enough to run in well under a second.

## 6. Vehicle parameter ranges (sanity check)

| Class        | mass (kg) | power (kW) | Cd·A | Cl·A | mu   |
| ------------ | --------- | ---------- | ---- | ---- | ---- |
| Road sport   | 1500      | 250        | 0.70 | 0.5  | 1.20 |
| GT3          | 1300      | 360        | 1.10 | 3.2  | 1.55 |
| LMP2         |  950      | 400        | 0.95 | 4.0  | 1.65 |
| F1           |  800      | 750        | 1.20 | 5.5  | 1.80 |

Adjust defaults in `physics.py` `Vehicle` to taste.

## 7. Validation ideas (TODO)

- Reproduce a published QSS lap time for a known car on a known track
  (e.g. RaceTech-style examples).
- Cross-check straight-line top speed against `power = drag * v` →
  `v_top = (2*P / (rho * Cd*A))^(1/3)`.
- Check braking distance from 200 → 100 km/h against a friction-only model.

## 8. Open questions

- Best place to introduce tire load sensitivity? Likely a `mu(N)` callable on
  `Vehicle`, called inside `max_cornering_speed` and the longitudinal limits.
- Do we want signed lateral acceleration to plot G-G diagrams later? If so,
  preserve curvature sign through `track.py`.
- Sector definitions: probably a separate `sectors.csv` referencing
  `distance_m` cut points.
