"""Pull a fast lap from FastF1, derive (distance, curvature) from X/Y, and
write the inputs the simulator needs.

Usage:
    python fastf1_loader.py --year 2024 --gp Monza --session Q --driver VER

Outputs:
    data/track_layout.csv       distance_m, curvature_1pm
    data/reference_lap.csv      distance_m, x_m, y_m, speed_ms  (for plotting)

Notes:
- FastF1 X/Y position samples are in tenths of a meter — we convert to meters.
- Curvature is computed from successive unit-tangent vectors:
      kappa(i) ~ |dtheta| / ds
  Then we Savitzky–Golay-smooth to remove GPS noise (small windows, otherwise
  you flatten real corners).
"""

from __future__ import annotations
import argparse
from pathlib import Path
import numpy as np
import pandas as pd

ROOT = Path(__file__).parent
DATA = ROOT / "data"


# Curvature derivation is shared with racing_line.py so both pipelines
# (main.py loading track_layout.csv, optimize_line.py rebuilding lines from
# X/Y) produce identical results.
from racing_line import _curvature_from_xy as curvature_from_xy


def load_fastf1_lap(year: int, gp: str, session_name: str, driver: str,
                    cache_dir: str = "fastf1_cache"):
    import fastf1
    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    fastf1.Cache.enable_cache(cache_dir)

    session = fastf1.get_session(year, gp, session_name)
    session.load(telemetry=True, weather=False, messages=False)
    laps = session.laps.pick_drivers(driver)
    fast = laps.pick_fastest()

    # Merged telemetry has Time, X, Y, Speed all on one timeline,
    # so add_distance() works in one shot.
    tel = fast.get_telemetry().add_distance()

    x = tel["X"].to_numpy(dtype=float) / 10.0   # tenths of m -> m
    y = tel["Y"].to_numpy(dtype=float) / 10.0
    s = tel["Distance"].to_numpy(dtype=float)
    speed_ms = tel["Speed"].to_numpy(dtype=float) / 3.6
    # FastF1 Brake channel: bool / 0-1 indicating brake pedal application
    brake = np.asarray(tel["Brake"], dtype=float) if "Brake" in tel.columns \
        else np.zeros_like(speed_ms)
    throttle = (
        tel["Throttle"].to_numpy(dtype=float) / 100.0
        if "Throttle" in tel.columns else np.zeros_like(speed_ms)
    )
    # FastF1 nGear: integer 1..8, 0 = neutral
    gear = (
        tel["nGear"].to_numpy(dtype=int)
        if "nGear" in tel.columns else np.zeros_like(speed_ms, dtype=int)
    )
    rpm = (
        tel["RPM"].to_numpy(dtype=float)
        if "RPM" in tel.columns else np.zeros_like(speed_ms)
    )

    return {
        "lap_time_s": fast["LapTime"].total_seconds(),
        "x": x, "y": y, "distance": s, "speed_ms": speed_ms,
        "brake": brake, "throttle": throttle, "gear": gear, "rpm": rpm,
        "driver": driver, "track": gp, "year": year, "session": session_name,
    }


def write_outputs(lap: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)

    # All FastF1 telemetry channels are already aligned by sample index
    # (they come from the same merged DataFrame). The arc length `s` is the
    # geometric distance derived from the raw X/Y — we use it as the distance
    # column without resampling. This guarantees that anyone who reads back
    # (x_m, y_m) and re-derives curvature gets the exact same answer as the
    # `kappa` we write to track_layout.csv, eliminating any drift between
    # the two pipelines (main.py vs optimize_line.py).
    s, kappa = curvature_from_xy(lap["x"], lap["y"])

    pd.DataFrame({"distance_m": s, "curvature_1pm": kappa}).to_csv(
        DATA / "track_layout.csv", index=False
    )
    pd.DataFrame({
        "distance_m": s,
        "x_m": lap["x"],
        "y_m": lap["y"],
        "speed_ms": lap["speed_ms"],
        "brake": np.asarray(lap["brake"]).astype(int),
        "throttle": lap["throttle"],
        "gear": np.asarray(lap["gear"]).astype(int),
        "rpm": lap["rpm"],
        "curvature_1pm": kappa,
    }).to_csv(DATA / "reference_lap.csv", index=False)

    print(f"Wrote: {DATA/'track_layout.csv'}  ({len(s)} samples)")
    print(f"Wrote: {DATA/'reference_lap.csv'}")
    print(f"Lap   : {lap['driver']} @ {lap['track']} {lap['year']} "
          f"{lap['session']}  =  {lap['lap_time_s']:.3f} s")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--year", type=int, default=2024)
    p.add_argument("--gp", default="Monza")
    p.add_argument("--session", default="Q", help="FP1/FP2/FP3/Q/R/Sprint")
    p.add_argument("--driver", default="VER")
    args = p.parse_args()

    lap = load_fastf1_lap(args.year, args.gp, args.session, args.driver)
    write_outputs(lap)


if __name__ == "__main__":
    main()
