"""Telemetry generator (Stage 2).

Source of synthetic-but-realistic telemetry packets. Three modes:

1. CSV replay (default) — reads the simulator's per-meter lap trace
   (../Lap Time Simulator/data/sim_telemetry.csv if available) and replays
   it at a configurable rate. This gives us samples that are physics-correct
   AND validated against Verstappen's real Monza lap.

2. CSV file path — read any Telemetry CSV (same schema as sim_telemetry.csv).

3. Synthetic — math-based fallback if no CSV is available, so the generator
   always works even on a fresh checkout.

Each emitted packet is a `TelemetrySample` (see schema.py). The generator
adds derived channels not present in the simulator's CSV (tire temperatures
that warm up over the lap, battery SoC that drains, small noise) so it
looks like a real ECU stream.
"""

from __future__ import annotations
import argparse
import asyncio
import math
import time
from pathlib import Path
from typing import AsyncIterator, Callable, Optional
import numpy as np
import pandas as pd

from .schema import TelemetrySample


HERE = Path(__file__).resolve().parents[2]
SIBLING_SIM_CSV = (HERE.parent / "Lap Time Simulator" / "data"
                   / "sim_telemetry.csv")


# ---------- CSV-driven generator ----------

def _load_csv(path: Path) -> pd.DataFrame:
    """Read a Telemetry CSV (skips '#' metadata lines from telemetry.py exports)."""
    return pd.read_csv(path, comment="#")


def _row_to_sample(row: pd.Series, lap: int, session_id: str,
                   tire_temp: tuple[float, float, float, float],
                   battery_soc: float, battery_temp: float) -> TelemetrySample:
    """Convert one CSV row into a TelemetrySample with derived channels."""
    return TelemetrySample(
        session_id=session_id,
        timestamp=float(row.get("time_s", 0.0)),
        speed=float(row["speed_ms"]),
        rpm=float(row.get("rpm", 0.0)),
        gear=int(row.get("gear", 0)),
        throttle=float(row.get("throttle", 0.0)),
        brake=float(row.get("brake", 0.0)),
        distance=float(row.get("distance_m", 0.0)),
        x=float(row["x_m"]) if "x_m" in row and pd.notna(row["x_m"]) else None,
        y=float(row["y_m"]) if "y_m" in row and pd.notna(row["y_m"]) else None,
        lat_g=float(row["lat_g"]) if "lat_g" in row else None,
        long_g=float(row["long_g"]) if "long_g" in row else None,
        tire_temp_fl=tire_temp[0], tire_temp_fr=tire_temp[1],
        tire_temp_rl=tire_temp[2], tire_temp_rr=tire_temp[3],
        battery_soc=battery_soc, battery_temp=battery_temp,
        lap=lap,
    )


def _tire_temp_for_sample(i: int, n: int, base_c: float = 80.0,
                           amp_c: float = 25.0,
                           noise: float = 1.0,
                           rng: Optional[np.random.Generator] = None
                           ) -> tuple[float, float, float, float]:
    """Synthesize a 4-tire temperature reading.

    Warms up to peak ~halfway through the lap, slightly higher on the
    outside corner tires (RR/FR for a left-dominated track). Adds noise."""
    rng = rng or np.random.default_rng(i)
    progress = i / max(n - 1, 1)
    # Warm-up curve: 1 - cos(pi*p) ranges 0..2
    warm = (1 - math.cos(math.pi * progress)) * 0.5 * amp_c
    base = base_c + warm
    fl = base + rng.normal(0, noise)
    fr = base + 3.0 + rng.normal(0, noise)   # outside front
    rl = base - 1.5 + rng.normal(0, noise)
    rr = base + 4.5 + rng.normal(0, noise)   # outside rear, hottest
    return float(fl), float(fr), float(rl), float(rr)


def _battery_for_sample(i: int, n: int, start_soc: float = 0.92,
                         drain_per_lap: float = 0.06,
                         base_temp_c: float = 45.0) -> tuple[float, float]:
    """Linear discharge over the lap + slight thermal rise."""
    progress = i / max(n - 1, 1)
    soc = max(0.0, start_soc - drain_per_lap * progress)
    temp = base_temp_c + 8.0 * progress
    return soc, temp


async def csv_stream(csv_path: Path | str,
                     session_id: str = "live",
                     hz: float = 20.0,
                     loop_laps: int = 1) -> AsyncIterator[TelemetrySample]:
    """Async generator yielding TelemetrySamples from a CSV at `hz` rate.

    The CSV is in distance-space (per-meter). We resample to a fixed-rate
    time-space stream by walking the time column at 1/hz intervals."""
    df = _load_csv(Path(csv_path))
    if "time_s" not in df:
        raise ValueError(f"{csv_path} has no time_s column")
    t_max = float(df["time_s"].iloc[-1])
    dt = 1.0 / hz
    rng = np.random.default_rng(0)

    for lap in range(1, loop_laps + 1):
        n_ticks = int(t_max / dt) + 1
        for i in range(n_ticks):
            t_sample = i * dt
            if t_sample > t_max:
                break
            # Look up the nearest row by time
            idx = int(np.searchsorted(df["time_s"].to_numpy(), t_sample))
            idx = min(max(idx, 0), len(df) - 1)
            row = df.iloc[idx]
            tire = _tire_temp_for_sample(i, n_ticks, rng=rng)
            soc, btemp = _battery_for_sample(i, n_ticks)
            yield _row_to_sample(
                row, lap=lap, session_id=session_id,
                tire_temp=tire, battery_soc=soc, battery_temp=btemp,
            )
            await asyncio.sleep(dt)


# ---------- synthetic fallback ----------

async def synthetic_stream(session_id: str = "live",
                            hz: float = 20.0,
                            duration_s: float = 60.0,
                            loop_laps: int = 1,
                            ) -> AsyncIterator[TelemetrySample]:
    """Math-based generator — works without any input file. Produces a
    plausible-looking speed/RPM trace plus realistic-ish driver inputs.

    If `loop_laps > 1`, each lap re-runs the same `duration_s` waveform
    but with monotonically-advancing timestamp + distance and an
    incrementing `lap` field, so Stage 3 lap analytics have something to
    work with even without a CSV trace."""
    dt = 1.0 / hz
    n = int(duration_s / dt)
    rng = np.random.default_rng(42)
    distance = 0.0
    t_offset = 0.0
    for lap in range(1, max(loop_laps, 1) + 1):
        for i in range(n):
            t_local = i * dt
            base = 65.0 + 25.0 * (0.5 + 0.5 * math.sin(t_local * 0.4))
            v = max(20.0, base - 30.0 * max(0.0, math.sin(t_local * 0.95)))
            distance += v * dt
            rpm = 4000 + 9000 * (v / 95.0)
            throttle = 1.0 if v > base else 0.4
            brake = 1.0 if v < 30 and base > 60 else 0.0
            gear = max(1, min(8, int(v / 12) + 1))
            tire = _tire_temp_for_sample(i, n, rng=rng)
            soc, btemp = _battery_for_sample(i, n)
            yield TelemetrySample(
                session_id=session_id, timestamp=t_offset + t_local,
                speed=v, rpm=rpm, gear=gear, throttle=throttle, brake=brake,
                distance=distance,
                lat_g=0.5 * math.sin(t_local * 1.3),
                long_g=0.2 * math.cos(t_local * 0.4),
                tire_temp_fl=tire[0], tire_temp_fr=tire[1],
                tire_temp_rl=tire[2], tire_temp_rr=tire[3],
                battery_soc=soc, battery_temp=btemp,
                lap=lap,
            )
            await asyncio.sleep(dt)
        t_offset += n * dt


# ---------- top-level helper ----------

def build_stream(csv_path: Optional[Path | str] = None,
                 session_id: str = "live", hz: float = 20.0,
                 loop_laps: int = 1, duration_s: float = 60.0):
    """Return the right async generator for the inputs we have."""
    if csv_path is None:
        if SIBLING_SIM_CSV.exists():
            csv_path = SIBLING_SIM_CSV
    if csv_path is not None and Path(csv_path).exists():
        return csv_stream(csv_path, session_id=session_id, hz=hz,
                          loop_laps=loop_laps)
    return synthetic_stream(session_id=session_id, hz=hz,
                             duration_s=duration_s,
                             loop_laps=loop_laps)


# ---------- CLI: print samples to stdout ----------

async def _print_loop(stream, n: int):
    i = 0
    async for sample in stream:
        i += 1
        d = sample.model_dump(exclude_none=True)
        print(d)
        if i >= n:
            break


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--csv", default=None, help="path to telemetry CSV")
    p.add_argument("--hz", type=float, default=20.0)
    p.add_argument("--n", type=int, default=10, help="number of samples to print")
    p.add_argument("--session", default="live")
    args = p.parse_args()
    stream = build_stream(csv_path=args.csv, session_id=args.session, hz=args.hz)
    asyncio.run(_print_loop(stream, args.n))


if __name__ == "__main__":
    main()
