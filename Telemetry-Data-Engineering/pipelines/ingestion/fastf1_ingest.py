"""FastF1 ingestion adapter (real F1 telemetry).

Pulls car telemetry from the FIA's public timing feed via the `fastf1`
library and converts it to `TelemetrySample` objects so the rest of
the platform (cleaning, lap analytics, predictive, dashboards) can
treat it identically to synthetic generator data.

FastF1's public feed gives us:

  ✓ Speed (km/h)     → speed (m/s)
  ✓ RPM              → rpm
  ✓ nGear            → gear
  ✓ Throttle (0-100) → throttle (0-1)
  ✓ Brake (boolean)  → brake (0/1)
  ✓ Distance         → distance (m)
  ✓ X, Y (1/10 m)    → x, y (m)
  ✗ tire temperatures, battery SoC, lat/long g    not in the public feed

That last gap is the whole point of this adapter: real wire data
doesn't carry the tire/battery channels (teams keep those proprietary),
so the rest of the stack naturally exercises its "optional channels
missing" paths.

Usage:

    from pipelines.ingestion.fastf1_ingest import load_fastf1_session
    samples, session_id = load_fastf1_session(
        year=2023, gp="Monza", session="Q", driver="VER",
        laps=None,            # all → "fastest" → list of lap nums
    )

The CLI:

    python -m pipelines.ingestion.fastf1_ingest \
        --year 2023 --gp Monza --session Q --driver VER --post

`--post` uploads to the running server's `/ingest/fastf1` endpoint;
omit it to just dump the count.
"""

from __future__ import annotations
import argparse
import logging
import re
import sys
import time
from pathlib import Path
from typing import Iterable, Optional, Union

import pandas as pd

from backend.telemetry.schema import TelemetrySample

log = logging.getLogger(__name__)

DEFAULT_CACHE_DIR = Path("data/fastf1-cache")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def session_id_for(year: int, gp: str, session: str, driver: str) -> str:
    """Stable, descriptive session id."""
    return f"f1-{year}-{_slug(gp)}-{session.upper()}-{driver.upper()}"


def load_fastf1_session(*,
                         year: int,
                         gp: str,
                         session: str = "Q",
                         driver: str,
                         laps: Union[None, str, Iterable[int]] = None,
                         cache_dir: Union[str, Path] = DEFAULT_CACHE_DIR,
                         ) -> tuple[list[TelemetrySample], str]:
    """Load one driver's telemetry from a FastF1 session.

    Args:
      year: e.g. 2023.
      gp:   "Monza", "Spa", "Bahrain", … (FastF1 matches loosely)
      session: "FP1" / "FP2" / "FP3" / "Q" / "SQ" / "S" / "R"
      driver: 3-letter code, e.g. "VER", "HAM", "LEC"
      laps: ``None`` → fastest lap only. ``"all"`` → every lap with
            telemetry. An iterable of lap numbers → those laps.
      cache_dir: FastF1's on-disk cache; reused across runs to avoid
                 re-downloading from the FIA's servers.

    Returns:
      ``(samples, session_id)``.

    Notes on the conversion:
      - FastF1's `Speed` is in km/h; we store metres/second.
      - `Throttle` is 0-100; we store [0, 1].
      - `Brake` is a boolean (the FIA doesn't publish brake pressure
        on the public feed); we store 0.0 / 1.0 to match the schema.
      - Lap timing field `Time` is per-lap; we accumulate a
        session-wide timestamp ourselves.
      - X/Y positions are in 1/10 m; we multiply by 0.1 → metres.
    """
    # Late import keeps fastf1 optional for users who never touch it.
    import fastf1                                       # noqa: WPS433

    Path(cache_dir).mkdir(parents=True, exist_ok=True)
    try:
        fastf1.Cache.enable_cache(str(cache_dir))
    except Exception:                                  # noqa: BLE001
        log.debug("fastf1 cache already enabled")

    log.info("Loading FastF1 session %d %s %s for %s",
              year, gp, session, driver)
    s = fastf1.get_session(year, gp, session)
    s.load(laps=True, telemetry=True, weather=False, messages=False)

    drv_laps = s.laps.pick_drivers(driver.upper())
    if drv_laps.empty:
        raise ValueError(f"no laps for driver {driver!r} in "
                          f"{year} {gp} {session}")

    # Decide which laps to pull. Keep the original `Laps` slice so the
    # rows retain FastF1's `Lap` class (which carries `.get_telemetry()`).
    # `pd.DataFrame([fastest])` would strip those methods.
    if laps is None:
        fastest = drv_laps.pick_fastest()
        if fastest is None or pd.isna(fastest.get("LapNumber")):
            raise ValueError(
                f"FastF1 reports no fastest lap for {driver!r} in "
                f"{year} {gp} {session}"
            )
        target = drv_laps[drv_laps["LapNumber"] == fastest["LapNumber"]]
    elif isinstance(laps, str) and laps.lower() == "quick":
        # "Quick" laps — FastF1's filter for representative timed laps
        # (drops out-laps, in-laps, and slow stints). This is what a
        # race engineer wants when they say "show me the laps".
        target = drv_laps.pick_quicklaps()
    elif isinstance(laps, str) and laps.lower() == "all":
        target = drv_laps
    else:
        wanted = set(int(x) for x in laps)
        target = drv_laps[drv_laps["LapNumber"].isin(wanted)]

    sid = session_id_for(year, gp, session, driver)
    samples: list[TelemetrySample] = []
    t_offset = 0.0
    dist_offset = 0.0

    for _, lap in target.iterrows():
        try:
            tel = lap.get_telemetry()
        except Exception:                              # noqa: BLE001
            log.warning("skipping lap %s — telemetry unavailable",
                         lap.get("LapNumber"))
            continue
        if tel is None or len(tel) == 0:
            continue

        # Lap-local time / distance origin
        t0 = tel["Time"].iloc[0].total_seconds()
        d0 = float(tel["Distance"].iloc[0]) if pd.notna(
            tel["Distance"].iloc[0]) else 0.0

        for _, row in tel.iterrows():
            t_lap = row["Time"].total_seconds() - t0
            d_lap = (float(row["Distance"]) - d0) if pd.notna(
                row.get("Distance")) else 0.0
            # FastF1 occasionally publishes Throttle > 100 (KERS / overtake
            # overlay on the FIA feed). Clip into the schema's [0,1] range —
            # that's the adapter's job; the schema stays strict.
            thr = (float(row["Throttle"]) / 100.0
                    if pd.notna(row["Throttle"]) else 0.0)
            thr = max(0.0, min(1.0, thr))
            samples.append(TelemetrySample(
                session_id=sid,
                timestamp=t_offset + t_lap,
                speed=float(row["Speed"]) / 3.6 if pd.notna(row["Speed"]) else 0.0,
                rpm=float(row["RPM"]) if pd.notna(row["RPM"]) else 0.0,
                gear=int(row["nGear"]) if pd.notna(row["nGear"]) else 0,
                throttle=thr,
                brake=1.0 if bool(row["Brake"]) else 0.0,
                distance=dist_offset + d_lap,
                x=float(row["X"]) * 0.1 if pd.notna(row.get("X")) else None,
                y=float(row["Y"]) * 0.1 if pd.notna(row.get("Y")) else None,
                lap=int(lap["LapNumber"]),
                lap_time=(lap["LapTime"].total_seconds()
                            if pd.notna(lap.get("LapTime"))
                            and lap.get("LapTime") is not None else None),
            ))

        # Advance the session-wide offsets for the next lap.
        t_offset += tel["Time"].iloc[-1].total_seconds() - t0
        dist_offset += float(tel["Distance"].iloc[-1]) - d0

    log.info("FastF1: %d samples across %d lap(s) → session=%s",
              len(samples), len(target), sid)
    return samples, sid


# ---------- CLI ----------

def _post_to_server(samples: list[TelemetrySample],
                     session_id: str,
                     *, base_url: str,
                     run_pipeline: bool) -> dict:
    """Stream samples into the running server via /ingest/csv.

    We could call run_pipeline() in-process — but in-process would
    bypass the live broadcaster + browser dashboard, which is the
    whole reason to push to a running server. The CSV upload path
    runs the same cleaning + processing pipeline and persists
    everything, so it's the right hook.
    """
    import httpx                                       # late import
    import io, csv

    # Build a CSV buffer matching the schema TelemetrySample exposes.
    cols = [
        "session_id", "timestamp", "speed", "rpm", "gear",
        "throttle", "brake", "distance", "x", "y",
        "lat_g", "long_g",
        "tire_temp_fl", "tire_temp_fr", "tire_temp_rl", "tire_temp_rr",
        "battery_soc", "battery_temp", "lap", "lap_time",
    ]
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(cols)
    for s in samples:
        d = s.model_dump()
        w.writerow(["" if d.get(c) is None else d[c] for c in cols])
    body = buf.getvalue().encode("utf-8")

    url = (f"{base_url.rstrip('/')}/ingest/csv?session_id={session_id}"
           f"&run_pipeline_flag={'true' if run_pipeline else 'false'}")
    files = {"file": (f"{session_id}.csv", body, "text/csv")}
    r = httpx.post(url, files=files, timeout=60.0)
    r.raise_for_status()
    return r.json()


def main() -> None:                                    # pragma: no cover
    p = argparse.ArgumentParser(
        description="Ingest a FastF1 session into the telemetry platform.",
    )
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--gp", required=True,
                    help="e.g. Monza, Spa, Bahrain")
    p.add_argument("--session", default="Q",
                    choices=["FP1", "FP2", "FP3", "Q", "SQ", "S", "R"])
    p.add_argument("--driver", required=True,
                    help="3-letter code: VER, HAM, LEC, …")
    p.add_argument("--laps", default="fastest",
                    help="'fastest', 'all', or comma list e.g. 12,13,14")
    p.add_argument("--cache", type=Path, default=DEFAULT_CACHE_DIR)
    p.add_argument("--post", action="store_true",
                    help="POST to the running server's /ingest/csv "
                         "instead of just printing the count")
    p.add_argument("--server", default="http://localhost:8000")
    p.add_argument("--skip-pipeline", action="store_true",
                    help="when posting, skip the cleaning+processing run")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO,
                         format="%(asctime)s %(levelname)s %(message)s")

    if args.laps == "fastest":
        laps_arg: Optional[Union[str, Iterable[int]]] = None
    elif args.laps == "all":
        laps_arg = "all"
    else:
        laps_arg = [int(x) for x in args.laps.split(",")]

    started = time.time()
    samples, sid = load_fastf1_session(
        year=args.year, gp=args.gp, session=args.session,
        driver=args.driver, laps=laps_arg, cache_dir=args.cache,
    )
    elapsed = time.time() - started
    print(f"loaded {len(samples)} samples in {elapsed:.1f}s  →  session={sid}")
    if not args.post:
        return

    started = time.time()
    result = _post_to_server(
        samples, sid, base_url=args.server,
        run_pipeline=not args.skip_pipeline,
    )
    elapsed = time.time() - started
    print(f"posted in {elapsed:.1f}s. server response keys: "
          f"{', '.join(sorted(result.keys()))}")
    if "status" in result:
        print(f"  pipeline status: {result['status']}")
    if "n_lap_metrics" in result:
        print(f"  lap_metrics:     {result['n_lap_metrics']}")
    if "n_events" in result:
        print(f"  events:          {result['n_events']}")
    print(f"  read it at:      {args.server}/sessions/{sid}/report.md")


if __name__ == "__main__":     # pragma: no cover
    main()
