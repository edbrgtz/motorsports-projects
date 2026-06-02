"""Compare the simulator against the FastF1 reference lap.

Run after fastf1_loader.py. Reports:
  - lap time delta (sim − real)
  - max / min / mean / RMS speed delta in km/h
  - per-third (sector) lap time and speed RMS

This isn't a unit test — it's a calibration tool. Tune the Vehicle
parameters in main.py (f1_2024) until the deltas shrink.
"""

from pathlib import Path
import numpy as np
import pandas as pd

from track import Track
from main import simulate, f1_2024, REF_CSV, TRACK_CSV, PHASE_BRAKE


def _fmt(x: float, unit: str = "") -> str:
    sign = "+" if x >= 0 else ""
    return f"{sign}{x:.3f}{unit}"


def _brake_zones(mask: np.ndarray) -> list[tuple[int, int]]:
    """Return list of (start_idx, end_idx_exclusive) for runs of True."""
    zones = []
    in_zone = False
    start = 0
    for i, b in enumerate(mask):
        if b and not in_zone:
            start = i
            in_zone = True
        elif not b and in_zone:
            zones.append((start, i))
            in_zone = False
    if in_zone:
        zones.append((start, len(mask)))
    return zones


def main() -> None:
    if not REF_CSV.exists():
        raise SystemExit(
            "data/reference_lap.csv not found. Run fastf1_loader.py first."
        )

    track = Track.from_csv(str(TRACK_CSV), name="Track", ds=1.0)
    vehicle = f1_2024()
    sim = simulate(track, vehicle)
    sim_speed = sim["speed"]
    sim_t     = sim["lap_time"]
    phase     = sim["phase"]

    ref = pd.read_csv(REF_CSV)
    trapezoid = getattr(np, "trapezoid", np.trapz)  # numpy 2.x rename
    real_t = float(trapezoid(1.0 / np.maximum(ref["speed_ms"], 1e-3),
                             ref["distance_m"]))
    real_speed = np.interp(track.distance, ref["distance_m"], ref["speed_ms"])

    delta = (sim_speed - real_speed) * 3.6  # km/h

    print(f"Track length    : {track.length:.0f} m")
    print(f"Real lap time   : {real_t:.3f} s   (integrated from FastF1 speed)")
    print(f"Sim lap time    : {sim_t:.3f} s")
    print(f"Delta (sim-real): {_fmt(sim_t - real_t, ' s')}   "
          f"({100*(sim_t - real_t)/real_t:+.2f}%)")
    print()
    print("Speed delta (sim - real), km/h:")
    print(f"  mean : {_fmt(float(delta.mean()))}")
    print(f"  RMS  : {float(np.sqrt(np.mean(delta**2))):.3f}")
    print(f"  max  : {_fmt(float(delta.max()))}   at "
          f"d={track.distance[int(np.argmax(delta))]:.0f} m")
    print(f"  min  : {_fmt(float(delta.min()))}   at "
          f"d={track.distance[int(np.argmin(delta))]:.0f} m")
    print()

    # Per-third sector breakdown
    n = len(track.distance)
    bounds = [0, n // 3, 2 * n // 3, n]
    print("Per-sector RMS speed delta (km/h):")
    for i, (a, b) in enumerate(zip(bounds[:-1], bounds[1:]), start=1):
        d = delta[a:b]
        s_a, s_b = track.distance[a], track.distance[b - 1]
        print(f"  S{i} ({s_a:5.0f}-{s_b:5.0f} m): "
              f"RMS={float(np.sqrt(np.mean(d**2))):5.2f}  "
              f"mean={float(d.mean()):+5.2f}")
    print()

    # ---- braking-zone analysis (Milestone 2) ----
    sim_brake = (phase == PHASE_BRAKE)
    if "brake" in ref.columns:
        real_brake = np.interp(track.distance, ref["distance_m"],
                               ref["brake"].astype(float)) > 0.5
        inter = float(np.sum(sim_brake & real_brake))
        union = float(np.sum(sim_brake | real_brake))
        jaccard = inter / union if union > 0 else float("nan")
        print(f"Brake-zone overlap (Jaccard): {jaccard:.3f}  "
              f"(1.0 = perfect)")
        print(f"  Sim braking : {sim_brake.mean()*100:.1f}% of the lap")
        print(f"  Real braking: {real_brake.mean()*100:.1f}% of the lap")
        print()

        sim_zones = _brake_zones(sim_brake)
        real_zones = _brake_zones(real_brake)
        print(f"Detected brake zones: sim={len(sim_zones)}  real={len(real_zones)}")
        # Match each sim zone to the nearest real zone by start distance
        if real_zones:
            real_starts = np.array([track.distance[a] for a, _ in real_zones])
            print(f"  {'sim start':>10s} {'real start':>11s} "
                  f"{'Δ start':>9s} {'sim len':>8s} {'real len':>9s}")
            for a, b in sim_zones[:12]:
                s_start = track.distance[a]
                j = int(np.argmin(np.abs(real_starts - s_start)))
                ra, rb = real_zones[j]
                print(f"  {s_start:10.0f} {track.distance[ra]:11.0f} "
                      f"{s_start - track.distance[ra]:+9.0f} "
                      f"{track.distance[b-1]-s_start:8.0f} "
                      f"{track.distance[rb-1]-track.distance[ra]:9.0f}")
    else:
        zones = _brake_zones(sim_brake)
        print(f"Sim brake zones: {len(zones)}  "
              f"({sim_brake.mean()*100:.1f}% of lap)")
        print("  (re-run fastf1_loader.py to get the real Brake channel "
              "for overlap analysis)")


if __name__ == "__main__":
    main()
