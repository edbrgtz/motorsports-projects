"""Telemetry replay (Milestone 8).

Loads a saved Telemetry CSV and regenerates the standard race-engineer
plots without re-running the simulator. Demonstrates the round-trip:
  sim run → main.py exports data/sim_telemetry.csv → tele_replay.py replays

Usage:
    python3 tele_replay.py                            # default sim_telemetry.csv
    python3 tele_replay.py path/to/other.csv
    python3 tele_replay.py --compare data/reference_lap.csv
"""

from __future__ import annotations
import argparse
from pathlib import Path

from telemetry import Telemetry
from visualization import (
    plot_dashboard, plot_driver_comparison, plot_sector_analysis,
)

ROOT = Path(__file__).parent
PLOTS = ROOT / "plots"
DEFAULT_TELE = ROOT / "data" / "sim_telemetry.csv"


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("path", nargs="?", default=str(DEFAULT_TELE),
                   help="path to a telemetry CSV (default: data/sim_telemetry.csv)")
    p.add_argument("--compare", default=None,
                   help="path to a reference telemetry CSV for driver comparison")
    p.add_argument("--sectors", type=int, default=3)
    args = p.parse_args()

    tele = Telemetry.from_csv(args.path)
    print(f"Loaded  : {args.path}")
    print(f"  name      : {tele.name}")
    print(f"  vehicle   : {tele.vehicle_name}")
    print(f"  track     : {tele.track_name}")
    print(f"  lap time  : {tele.lap_time_s:.3f} s")
    print(f"  samples   : {len(tele.time)}")
    print(f"  channels  : speed, throttle, brake, gear, rpm, lat_g, long_g"
          f"{', x/y' if tele.x is not None else ''}"
          f"{', wheel loads' if tele.fz_fl is not None else ''}")

    plot_dashboard(
        tele=tele,
        title=f"{tele.vehicle_name} @ {tele.track_name} — dashboard "
              f"({tele.lap_time_s:.3f} s)",
        out_path=PLOTS / "dashboard.png",
    )
    print(f"Saved   : plots/dashboard.png")

    if args.compare:
        other = Telemetry.from_csv(args.compare) if args.compare.endswith(".csv") \
                and ("sim_telemetry" in args.compare or "tele" in args.compare) \
                else Telemetry.from_reference_lap(args.compare, name="reference")
        plot_driver_comparison(
            sim_tele=tele, real_tele=other,
            title=f"{tele.name} vs {other.name} — driver comparison",
            out_path=PLOTS / "driver_comparison.png",
        )
        plot_sector_analysis(
            sim_tele=tele, real_tele=other, n_sectors=args.sectors,
            title=f"{tele.name} vs {other.name} — sector analysis "
                  f"(Δ {tele.lap_time_s - other.lap_time_s:+.3f} s)",
            out_path=PLOTS / "sector_analysis.png",
        )
        print(f"Saved   : plots/driver_comparison.png")
        print(f"Saved   : plots/sector_analysis.png")


if __name__ == "__main__":
    main()
