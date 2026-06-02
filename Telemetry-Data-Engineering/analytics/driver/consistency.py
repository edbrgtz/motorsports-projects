"""Driver consistency metrics (Stage 3).

Race engineers grade drivers on three things:

  1. lap-time consistency  → σ of lap times around the mean
  2. braking consistency   → how clean and repeatable the brake trace is
                              (a "stabby" foot is slower than a smooth one)
  3. throttle smoothness   → how smoothly throttle is applied/released —
                              a noisy pedal upsets balance mid-corner.

This module produces:

  - ConsistencyReport with σ, mean, CV (coefficient of variation, %)
  - PedalSmoothness for throttle and brake — jerk-style metric, i.e. the
    average absolute change of the pedal per second. Higher = stabbier.
  - A 0-100 driver-consistency score so the dashboard can show a single
    headline number.

The standard deviation is the textbook one:

       σ = sqrt( (1/N) Σ (x_i − μ)² )

We use the population (N) form, not the sample (N-1) form — every lap is
recorded, no sampling involved.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Iterable, Optional

import math

from backend.telemetry.schema import TelemetrySample
from analytics.lap_analysis.lap_summary import LapSummary


@dataclass
class ConsistencyReport:
    """Lap-time consistency summary."""
    n_laps: int
    mean_lap_time: float
    std_dev: float                # σ (s)
    cv_pct: float                 # 100 * σ / μ
    best_lap: float
    worst_lap: float
    spread: float                 # worst − best, s


@dataclass
class PedalSmoothness:
    """How clean a single pedal trace is across the session."""
    channel: str                  # "throttle" or "brake"
    avg_abs_rate: float           # average |d/dt| (units / s)
    peak_rate: float              # max |d/dt|
    samples: int


@dataclass
class DriverConsistency:
    lap_times: ConsistencyReport
    throttle: PedalSmoothness
    brake: PedalSmoothness
    # Composite score: 100 = robot-smooth, 0 = chaos. Built from CV%,
    # throttle jerk, and brake jerk normalised against typical pro values.
    score: float


# ---------- numeric helpers ----------

def population_std(xs: list[float]) -> float:
    """σ = sqrt( (1/N) Σ (x_i − μ)² ) — the formula in the brief."""
    n = len(xs)
    if n == 0:
        return 0.0
    mu = sum(xs) / n
    var = sum((x - mu) ** 2 for x in xs) / n
    return math.sqrt(var)


def _pedal_smoothness(samples: list[TelemetrySample], channel: str
                      ) -> PedalSmoothness:
    """Average |Δpedal / Δt| over consecutive samples. Captures the same
    intuition as jerk: how *snappily* the input changes."""
    if len(samples) < 2:
        return PedalSmoothness(channel=channel, avg_abs_rate=0.0,
                               peak_rate=0.0, samples=len(samples))
    rates: list[float] = []
    peak = 0.0
    for a, b in zip(samples, samples[1:]):
        dt = b.timestamp - a.timestamp
        if dt <= 0:
            continue
        va = getattr(a, channel)
        vb = getattr(b, channel)
        r = abs(vb - va) / dt
        rates.append(r)
        if r > peak:
            peak = r
    avg = sum(rates) / len(rates) if rates else 0.0
    return PedalSmoothness(channel=channel, avg_abs_rate=avg,
                           peak_rate=peak, samples=len(samples))


# ---------- top-level ----------

def lap_time_consistency(lap_times: list[float]) -> Optional[ConsistencyReport]:
    """Build a ConsistencyReport from a list of completed lap times.

    Returns None if fewer than 2 laps (σ is meaningless with N=1).
    """
    if len(lap_times) < 2:
        return None
    mu = sum(lap_times) / len(lap_times)
    sigma = population_std(lap_times)
    return ConsistencyReport(
        n_laps=len(lap_times),
        mean_lap_time=mu,
        std_dev=sigma,
        cv_pct=100.0 * sigma / mu if mu > 0 else 0.0,
        best_lap=min(lap_times),
        worst_lap=max(lap_times),
        spread=max(lap_times) - min(lap_times),
    )


def driver_consistency(samples: Iterable[TelemetrySample],
                       completed_laps: list[LapSummary],
                       ) -> Optional[DriverConsistency]:
    """End-to-end driver consistency analysis for a session.

    Needs both the raw samples (for pedal jerk) and the per-lap summaries
    (for lap-time σ) — they're already available from `analyze_session`.
    Returns None if there aren't at least two complete laps.
    """
    samples = list(samples)
    completes = [lp for lp in completed_laps if lp.is_complete]
    if len(completes) < 2:
        return None

    report = lap_time_consistency([lp.lap_time for lp in completes])
    assert report is not None  # checked above

    thr = _pedal_smoothness(samples, "throttle")
    brk = _pedal_smoothness(samples, "brake")
    score = _consistency_score(report.cv_pct, thr.avg_abs_rate, brk.avg_abs_rate)
    return DriverConsistency(
        lap_times=report, throttle=thr, brake=brk, score=score,
    )


def _consistency_score(cv_pct: float, thr_rate: float, brk_rate: float
                       ) -> float:
    """Composite 0-100 driver consistency score.

    Targets that a top driver would meet (calibrated against the synthetic
    generator + real-pro reference data we'll wire in at Stage 8):
      - CV%        : 0.3% or less is excellent
      - throttle   : avg |d/dt| ~ 2.0 /s is normal modulation
      - brake      : avg |d/dt| ~ 2.5 /s is normal modulation
    Each component is mapped to 0-100 with a soft penalty curve, then
    averaged. The exact thresholds are tunable in code review — Stage 6
    will replace them with a learnt model.
    """
    def soft(value: float, good: float, bad: float) -> float:
        if value <= good:
            return 100.0
        if value >= bad:
            return 0.0
        return 100.0 * (1.0 - (value - good) / (bad - good))
    s_cv = soft(cv_pct,   0.3, 3.0)
    s_th = soft(thr_rate, 2.0, 12.0)
    s_br = soft(brk_rate, 2.5, 12.0)
    return round((s_cv + s_th + s_br) / 3.0, 1)
