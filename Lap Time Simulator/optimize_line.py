"""Racing-line optimization (Milestone 7).

Compares VER's actual line against:
  - the same line shifted toward the inside of each corner
  - the same line shifted toward the outside of each corner
  - a spline-parameterized line whose offsets are optimized to minimize lap time

The line is expressed as a perpendicular offset from the reference (VER's
line) at each meter. Offsets are bounded ±OFFSET_LIMIT meters to stay
within a sensible "track width" envelope (we don't have real track edge
data — this is a soft constraint).

Outputs:
  plots/lines_on_track.png
  plots/velocity_heatmap.png
  data/optimized_line.csv      (distance, x, y, curvature) for the best line
"""

from __future__ import annotations
import argparse
from pathlib import Path
import time
import numpy as np
import pandas as pd

from main import simulate, f1_2024, REF_CSV, PLOTS
from racing_line import (
    Line, offset_line, offsets_from_control_points, evaluate_line,
)

ROOT = Path(__file__).parent
DATA = ROOT / "data"
OUT  = DATA / "optimized_line.csv"

OFFSET_LIMIT = 1.5     # meters — kept tight to avoid the optimizer chasing
                       # numerical artifacts from curvature smoothing.
N_CONTROL    = 12      # spline control points around the lap
SMOOTHNESS_PENALTY = 0.02  # seconds per (m)^2 of offset — discourages
                           # large deviations from the reference line.


# ---------- helpers ----------

def _load_reference_line() -> Line:
    if not REF_CSV.exists():
        raise SystemExit(
            "data/reference_lap.csv not found — run fastf1_loader.py first."
        )
    ref = pd.read_csv(REF_CSV)
    return Line.from_xy(
        x=ref["x_m"].to_numpy(),
        y=ref["y_m"].to_numpy(),
        name="reference (VER)",
    )


def _curvature_aware_offset_sign(ref: Line) -> np.ndarray:
    """Pre-compute a per-point "inside-of-corner" direction sign relative to
    the perpendicular offset convention. Positive offset is left-of-travel;
    if the corner curves left (heading turning left), inside is to the left
    → +1. If curving right, inside is to the right → −1. Straights = 0."""
    sign = np.where(ref.curvature > 0,  1.0,
            np.where(ref.curvature < 0, -1.0, 0.0))
    return sign


def lap_time_for_offsets(offsets: np.ndarray, ref: Line, vehicle,
                         ds: float = 2.0) -> float:
    """Build a line from ref + offsets, run the simulator, return lap time."""
    line = offset_line(ref, offsets, name="candidate")
    sim, _ = evaluate_line(line, vehicle, simulate, ds=ds)
    return float(sim["lap_time"])


def lap_time_for_controls(control_offsets: np.ndarray, ref: Line, vehicle,
                          ds: float = 2.0) -> float:
    """Spline-interpolate control points onto the ref grid, then evaluate."""
    offsets = offsets_from_control_points(ref.length, len(ref.distance),
                                          control_offsets)
    return lap_time_for_offsets(offsets, ref, vehicle, ds=ds)


# ---------- main ----------

def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--n-control", type=int, default=N_CONTROL)
    p.add_argument("--limit-m",   type=float, default=OFFSET_LIMIT)
    p.add_argument("--max-iter",  type=int, default=300)
    p.add_argument("--ds",        type=float, default=2.0,
                   help="grid step during optimization (m). Final pass uses ds=1.")
    args = p.parse_args()

    ref     = _load_reference_line()
    vehicle = f1_2024()

    # 1) Baseline: VER's actual line
    sim_ref, _ = evaluate_line(ref, vehicle, simulate, ds=1.0)
    t_ref = sim_ref["lap_time"]
    print(f"Reference (VER)   : {t_ref:.3f} s")

    # 2) Hand-built variants — smooth-curvature-weighted offset (positive in
    # corners that turn left, negative in corners that turn right), softened
    # by tanh so the sign transition near zero curvature stays smooth and
    # the resulting line never self-intersects.
    soft_sign = np.tanh(ref.curvature * 80.0)   # ~ ±1 in corners, 0 on straights
    inside_offsets  = -2.0 * soft_sign
    outside_offsets = +2.0 * soft_sign

    inside_line  = offset_line(ref, inside_offsets,  name="inside line")
    outside_line = offset_line(ref, outside_offsets, name="outside line")

    try:
        sim_in,  _ = evaluate_line(inside_line,  vehicle, simulate, ds=1.0)
        sim_out, _ = evaluate_line(outside_line, vehicle, simulate, ds=1.0)
        print(f"Inside line (-2m) : {sim_in['lap_time']:.3f} s   "
              f"({sim_in['lap_time'] - t_ref:+.3f})")
        print(f"Outside line (+2m): {sim_out['lap_time']:.3f} s   "
              f"({sim_out['lap_time'] - t_ref:+.3f})")
    except Exception as e:
        # Hand-built variants can sometimes degenerate on noisy real telemetry;
        # the optimizer below is the proper test.
        print(f"Inside / outside variants skipped: {e}")
        sim_in = sim_out = None

    # 3) Spline optimization
    print()
    print(f"Optimizing {args.n_control} control points "
          f"(|offset| ≤ {args.limit_m} m) ...")

    from scipy.optimize import minimize
    x0 = np.zeros(args.n_control)  # start from the reference line (no offset)
    bounds = [(-args.limit_m, args.limit_m)] * args.n_control

    eval_count = [0]
    t_start = time.time()
    best = [float("inf"), x0.copy()]

    def objective(c):
        eval_count[0] += 1
        t = lap_time_for_controls(c, ref, vehicle, ds=args.ds)
        # Smoothness penalty: discourage large offsets unless they actually
        # earn enough lap-time to pay for them. Keeps the optimizer from
        # chasing curvature-smoothing artifacts.
        penalty = SMOOTHNESS_PENALTY * float(np.sum(c * c))
        score = t + penalty
        if score < best[0]:
            best[0] = score
            best[1] = c.copy()
            print(f"  eval {eval_count[0]:4d}: lap = {t:.3f} s "
                  f"({t - t_ref:+.3f})  |offset|² penalty = {penalty:.3f}",
                  end="\r", flush=True)
        return score

    result = minimize(
        objective, x0, method="Powell",
        bounds=bounds,
        options={"maxiter": args.max_iter, "xtol": 1e-3, "ftol": 1e-4},
    )
    print()
    print(f"Optimization done in {time.time()-t_start:.1f}s, "
          f"{eval_count[0]} evaluations")

    best_controls = best[1]
    best_offsets  = offsets_from_control_points(
        ref.length, len(ref.distance), best_controls
    )
    best_line = offset_line(ref, best_offsets, name="optimized")

    # Final evaluation on the high-resolution grid
    sim_opt, _ = evaluate_line(best_line, vehicle, simulate, ds=1.0)
    t_opt = sim_opt["lap_time"]
    print(f"Optimized lap time: {t_opt:.3f} s   "
          f"({t_opt - t_ref:+.3f} vs VER reference)")

    # 4) Save outputs
    OUT.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({
        "distance_m": best_line.distance,
        "x_m": best_line.x,
        "y_m": best_line.y,
        "curvature_1pm": best_line.curvature,
    }).to_csv(OUT, index=False)
    print(f"Saved: {OUT.relative_to(ROOT)}")

    # 5) Plots
    from visualization import plot_lines_on_track, plot_velocity_heatmap
    line_set = [
        (ref, sim_ref["speed"], "Reference (VER)", "#333333", "--"),
    ]
    if sim_in is not None:
        line_set.append((inside_line,  sim_in["speed"],
                         "Inside line (-2m)",  "#1f77b4", ":"))
    if sim_out is not None:
        line_set.append((outside_line, sim_out["speed"],
                         "Outside line (+2m)", "#2ca02c", ":"))
    line_set.append((best_line, sim_opt["speed"],
                     f"Optimized ({t_opt:.3f} s)", "#d62728", "-"))
    plot_lines_on_track(
        lines=line_set,
        title=f"{vehicle.name} — racing line comparison",
        out_path=PLOTS / "lines_on_track.png",
    )
    print(f"Saved: plots/lines_on_track.png")

    plot_velocity_heatmap(
        line=best_line, speed_ms=sim_opt["speed"],
        title=(f"{vehicle.name} — optimized line, velocity heatmap "
               f"({t_opt:.3f} s)"),
        out_path=PLOTS / "velocity_heatmap.png",
    )
    print(f"Saved: plots/velocity_heatmap.png")


if __name__ == "__main__":
    main()
