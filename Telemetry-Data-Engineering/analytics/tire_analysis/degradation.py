"""Tire degradation analysis (Stage 3).

Three signals tell a race engineer the tire is going off:

  1. lap times trend upward (the most obvious one)
  2. tire temperatures drift outside the operating window
  3. peak tire temperature per lap creeps up (heat soak)

This module fits a simple linear model to each of those signals over the
session and reports the slope as a "drop-off" estimate:

    lap_time(lap) ≈ a + b * lap          → b is the per-lap lap-time loss
    avg_temp(lap) ≈ c + d * lap          → d is the per-lap temp drift

The fit is the textbook least-squares one (no scikit-learn needed at
Stage 3 — that comes in Stage 8). The output is a TireDegradation report
plus per-lap rows the dashboard can chart directly.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Optional

from analytics.lap_analysis.lap_summary import LapSummary


@dataclass
class PerLapTireRow:
    lap: int
    lap_time: float
    max_tire_temp: Optional[float]
    avg_speed_kmh: float


@dataclass
class LinearTrend:
    slope: float           # units per lap
    intercept: float
    r_squared: float       # 0..1


@dataclass
class TireDegradation:
    n_laps_used: int
    lap_time_trend: Optional[LinearTrend]      # s per lap
    temp_trend: Optional[LinearTrend]          # °C per lap (on peak tire temp)
    laptime_dropoff_per_lap: Optional[float]   # alias of lap_time_trend.slope
    temp_drift_per_lap: Optional[float]
    per_lap: list[PerLapTireRow]
    # A blunt verdict the dashboard can show as a chip.
    verdict: str           # "fresh", "in-window", "degrading", "cliff"


# ---------- least-squares fit ----------

def _linfit(xs: list[float], ys: list[float]) -> Optional[LinearTrend]:
    n = len(xs)
    if n < 2:
        return None
    mx = sum(xs) / n
    my = sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    if sxx == 0:
        return None
    slope = sxy / sxx
    intercept = my - slope * mx
    sst = sum((y - my) ** 2 for y in ys)
    if sst == 0:
        r2 = 1.0
    else:
        ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
        r2 = max(0.0, 1.0 - ss_res / sst)
    return LinearTrend(slope=slope, intercept=intercept, r_squared=r2)


# ---------- top-level ----------

def analyze_tire_degradation(laps: list[LapSummary]) -> TireDegradation:
    """Build a TireDegradation report from per-lap summaries.

    Only complete laps with at least one valid tire-temp sample contribute
    to the temperature trend; lap-time trend always uses all complete laps.
    """
    completes = [lp for lp in laps if lp.is_complete]
    rows = [
        PerLapTireRow(
            lap=lp.lap,
            lap_time=lp.lap_time,
            max_tire_temp=lp.max_tire_temp,
            avg_speed_kmh=lp.avg_speed_kmh,
        ) for lp in completes
    ]

    # Lap-time trend (always)
    laptime_trend: Optional[LinearTrend] = None
    if len(rows) >= 2:
        laptime_trend = _linfit(
            [float(r.lap) for r in rows],
            [r.lap_time for r in rows],
        )

    # Tire-temp trend (only laps with temp data)
    temp_rows = [r for r in rows if r.max_tire_temp is not None]
    temp_trend: Optional[LinearTrend] = None
    if len(temp_rows) >= 2:
        temp_trend = _linfit(
            [float(r.lap) for r in temp_rows],
            [float(r.max_tire_temp) for r in temp_rows],  # type: ignore[arg-type]
        )

    laptime_dropoff = laptime_trend.slope if laptime_trend else None
    temp_drift = temp_trend.slope if temp_trend else None
    verdict = _verdict(laptime_dropoff, temp_drift, len(rows))

    return TireDegradation(
        n_laps_used=len(rows),
        lap_time_trend=laptime_trend,
        temp_trend=temp_trend,
        laptime_dropoff_per_lap=laptime_dropoff,
        temp_drift_per_lap=temp_drift,
        per_lap=rows,
        verdict=verdict,
    )


def _verdict(laptime_dropoff: Optional[float],
             temp_drift: Optional[float],
             n_laps: int) -> str:
    """Blunt human-readable verdict the dashboard can show as a chip."""
    if n_laps < 2 or laptime_dropoff is None:
        return "insufficient data"
    # A real F1 stint loses ~0.05-0.15 s/lap to deg in the working
    # window; > 0.4 s/lap is cliff. These bands intentionally err on the
    # side of calling things out so the engineer notices.
    if laptime_dropoff < 0.02 and (temp_drift is None or temp_drift < 1.5):
        return "fresh"
    if laptime_dropoff < 0.10 and (temp_drift is None or temp_drift < 3.0):
        return "in-window"
    if laptime_dropoff < 0.40:
        return "degrading"
    return "cliff"
