"""Monte Carlo driver consistency runner (Milestone 9).

Runs N laps with the driver's `consistency_sigma` perturbing each
driver-skill parameter draw-by-draw, then plots the lap-time distribution.
This is how real teams quantify "good driver vs lucky lap".

Usage:
    python3 monte_carlo.py                    # F1 Pro driver, 200 laps
    python3 monte_carlo.py --driver amateur --n 100
"""

from __future__ import annotations
import argparse
from pathlib import Path
import time
import numpy as np

from main import simulate, f1_2024, PLOTS
from track import Track
import driver as drv

ROOT = Path(__file__).parent
TRACK_CSV = ROOT / "data" / "track_layout.csv"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--driver", default="pro",
                   choices=["optimal", "pro", "amateur", "beginner"])
    p.add_argument("--n", type=int, default=200, help="number of MC laps")
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args()

    base = {"optimal": drv.OPTIMAL, "pro": drv.PRO,
            "amateur": drv.AMATEUR, "beginner": drv.BEGINNER}[args.driver]

    track = Track.from_csv(str(TRACK_CSV), name="Monza", ds=1.0)
    vehicle = f1_2024()
    rng = np.random.default_rng(args.seed)

    # Baseline (no perturbation)
    baseline_lap = simulate(track, vehicle, driver=base)["lap_time"]
    print(f"Baseline ({base.name}) lap: {baseline_lap:.3f} s")
    print(f"Running {args.n} Monte-Carlo laps with σ = {base.consistency_sigma}...")

    t_start = time.time()
    laps = np.empty(args.n)
    for i in range(args.n):
        d = base.perturbed(rng)
        sim = simulate(track, vehicle, driver=d)
        laps[i] = sim["lap_time"]
        if (i + 1) % 25 == 0:
            print(f"  {i+1:4d}/{args.n}  best={laps[:i+1].min():.3f}  "
                  f"mean={laps[:i+1].mean():.3f}", end="\r", flush=True)
    print()
    print(f"Done in {time.time() - t_start:.1f}s")
    print(f"  best   : {laps.min():.3f} s")
    print(f"  median : {np.median(laps):.3f} s")
    print(f"  mean   : {laps.mean():.3f} s")
    print(f"  worst  : {laps.max():.3f} s")
    print(f"  σ      : {laps.std():.3f} s")

    from visualization import plot_lap_distribution
    plot_lap_distribution(
        laps=laps,
        baseline=baseline_lap,
        driver_name=base.name,
        title=f"{base.name} — Monte Carlo lap distribution ({args.n} laps)",
        out_path=PLOTS / f"mc_{args.driver}.png",
    )
    print(f"Saved: plots/mc_{args.driver}.png")


if __name__ == "__main__":
    main()
