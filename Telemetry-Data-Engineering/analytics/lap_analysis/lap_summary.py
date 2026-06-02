"""Lap-level summary analytics (Stage 3).

From a flat sequence of TelemetrySample rows, produce:

  - one LapSummary per completed lap (time, sectors, max/min speed, …)
  - the fastest lap
  - the *theoretical optimal* lap (sum of fastest sector times — the
    classic "ideal lap" you see on every motorsport timing board)
  - a SessionLapAnalysis bundling all of the above

Sectors are defined by equal slices of `distance`. Stage 4 will let teams
configure per-track sector markers; for Stage 3 we infer the track
length from the longest completed lap and split it into three even
sectors, which is what every team's first-pass dashboard does.

Lap detection is driven by the `lap` column already present in
TelemetrySample — the generator increments it at each S/F crossing.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Iterable, Optional

from backend.telemetry.schema import TelemetrySample

DEFAULT_SECTORS = 3


# ---------- data classes ----------

@dataclass
class SectorTime:
    sector: int             # 1-based
    time: float             # seconds spent in this sector
    avg_speed_kmh: float


@dataclass
class LapSummary:
    """All scalar metrics for one completed lap."""
    lap: int
    samples: int
    lap_time: float
    start_t: float
    end_t: float
    distance_m: float
    max_speed_kmh: float
    min_speed_kmh: float
    avg_speed_kmh: float
    max_rpm: float
    avg_throttle: float
    avg_brake: float
    full_throttle_pct: float        # % of lap with throttle >= 0.99
    braking_pct: float              # % of lap with brake > 0.05
    max_tire_temp: Optional[float]
    avg_battery_soc: Optional[float]
    sectors: list[SectorTime] = field(default_factory=list)
    is_best: bool = False
    is_complete: bool = True        # False if this is a partial/in-progress lap


@dataclass
class SessionLapAnalysis:
    """Aggregate analysis for one session."""
    session_id: str
    track_length_m: float
    n_sectors: int
    laps: list[LapSummary]
    fastest_lap: Optional[LapSummary]
    sector_bests: list[float]               # one entry per sector
    optimal_lap_time: Optional[float]       # sum(sector_bests)
    # `gap_to_optimal_s` = best lap - optimal lap. The smaller, the more
    # the driver actually delivered their fastest sectors on a single lap.
    gap_to_optimal_s: Optional[float]


# ---------- core ----------

def _group_by_lap(samples: list[TelemetrySample]
                  ) -> dict[int, list[TelemetrySample]]:
    out: dict[int, list[TelemetrySample]] = {}
    for s in samples:
        out.setdefault(s.lap, []).append(s)
    for lap in out:
        out[lap].sort(key=lambda x: x.timestamp)
    return out


def _summarize_lap(lap_num: int,
                   samples: list[TelemetrySample],
                   track_length_m: float,
                   n_sectors: int,
                   is_complete: bool) -> LapSummary:
    """Compute every scalar metric for a single lap."""
    n = len(samples)
    t0 = samples[0].timestamp
    t1 = samples[-1].timestamp
    lap_time = t1 - t0
    speeds_kmh = [s.speed * 3.6 for s in samples]
    throttles = [s.throttle for s in samples]
    brakes = [s.brake for s in samples]
    rpms = [s.rpm for s in samples]

    tire_temps = [
        t for s in samples
        for t in (s.tire_temp_fl, s.tire_temp_fr,
                  s.tire_temp_rl, s.tire_temp_rr)
        if t is not None
    ]
    socs = [s.battery_soc for s in samples if s.battery_soc is not None]

    # Sectors. Slice by cumulative distance within the lap.
    sectors: list[SectorTime] = []
    distances = [s.distance for s in samples]
    d0 = distances[0]
    d_lap = max(distances[-1] - d0, 0.0)
    # Use the track length we believe in (longest observed lap distance)
    # so partial laps still get sensible sector boundaries.
    sec_size = max(track_length_m, d_lap) / n_sectors if n_sectors > 0 else 0.0
    if sec_size > 0:
        prev_t = t0
        prev_d = d0
        for s_idx in range(1, n_sectors + 1):
            boundary = d0 + s_idx * sec_size
            # find first sample whose distance crosses the boundary
            cross = None
            for s in samples:
                if s.distance >= boundary:
                    cross = s
                    break
            if cross is None:
                cross = samples[-1]
            sec_t = cross.timestamp - prev_t
            sec_d = cross.distance - prev_d
            avg = (sec_d / sec_t) * 3.6 if sec_t > 0 else 0.0
            sectors.append(SectorTime(
                sector=s_idx, time=sec_t, avg_speed_kmh=avg,
            ))
            prev_t = cross.timestamp
            prev_d = cross.distance

    return LapSummary(
        lap=lap_num,
        samples=n,
        lap_time=lap_time,
        start_t=t0,
        end_t=t1,
        distance_m=d_lap,
        max_speed_kmh=max(speeds_kmh),
        min_speed_kmh=min(speeds_kmh),
        avg_speed_kmh=sum(speeds_kmh) / n,
        max_rpm=max(rpms),
        avg_throttle=sum(throttles) / n,
        avg_brake=sum(brakes) / n,
        full_throttle_pct=100.0 * sum(1 for t in throttles if t >= 0.99) / n,
        braking_pct=100.0 * sum(1 for b in brakes if b > 0.05) / n,
        max_tire_temp=max(tire_temps) if tire_temps else None,
        avg_battery_soc=(sum(socs) / len(socs)) if socs else None,
        sectors=sectors,
        is_complete=is_complete,
    )


def analyze_session(samples: Iterable[TelemetrySample],
                    *, session_id: str = "",
                    n_sectors: int = DEFAULT_SECTORS,
                    min_samples_per_lap: int = 5,
                    track_length_m: Optional[float] = None,
                    ) -> SessionLapAnalysis:
    """Build a full lap-level analysis for a session.

    A "completed lap" is one whose successor lap exists (so we can be sure
    the driver actually crossed start/finish). The last in-progress lap is
    included with `is_complete=False`. Sparse laps (< `min_samples_per_lap`)
    are dropped — they're typically out-laps or warmup remnants.
    """
    samples = list(samples)
    if not samples:
        return SessionLapAnalysis(
            session_id=session_id, track_length_m=0.0, n_sectors=n_sectors,
            laps=[], fastest_lap=None, sector_bests=[], optimal_lap_time=None,
            gap_to_optimal_s=None,
        )

    by_lap = _group_by_lap(samples)
    lap_numbers = sorted(by_lap.keys())

    # Track length = longest lap distance we've observed.
    track_d = track_length_m or max(
        (by_lap[lap][-1].distance - by_lap[lap][0].distance)
        for lap in lap_numbers
    )

    completed = [lap for lap in lap_numbers if lap > 0
                 and len(by_lap[lap]) >= min_samples_per_lap]
    # A lap is "complete" if the next lap exists in the session.
    last_lap = max(completed) if completed else None

    laps: list[LapSummary] = []
    for lap in completed:
        is_complete = lap != last_lap
        laps.append(_summarize_lap(
            lap, by_lap[lap], track_d, n_sectors, is_complete,
        ))

    fastest: Optional[LapSummary] = None
    if laps:
        completes = [lp for lp in laps if lp.is_complete]
        if completes:
            fastest = min(completes, key=lambda lp: lp.lap_time)
            fastest.is_best = True

    # Optimal lap = sum of best sector times across all complete laps.
    sector_bests: list[float] = []
    optimal: Optional[float] = None
    gap: Optional[float] = None
    if laps and n_sectors > 0:
        best_per_sec: list[Optional[float]] = [None] * n_sectors
        for lp in laps:
            if not lp.is_complete or not lp.sectors:
                continue
            for sec in lp.sectors:
                idx = sec.sector - 1
                if 0 <= idx < n_sectors and (
                    best_per_sec[idx] is None or sec.time < best_per_sec[idx]
                ):
                    best_per_sec[idx] = sec.time
        if all(b is not None for b in best_per_sec):
            sector_bests = [float(b) for b in best_per_sec]  # type: ignore[arg-type]
            optimal = float(sum(sector_bests))
            if fastest is not None:
                gap = fastest.lap_time - optimal

    return SessionLapAnalysis(
        session_id=session_id,
        track_length_m=float(track_d),
        n_sectors=n_sectors,
        laps=laps,
        fastest_lap=fastest,
        sector_bests=sector_bests,
        optimal_lap_time=optimal,
        gap_to_optimal_s=gap,
    )


# ---------- lap comparisons ----------

@dataclass
class LapComparison:
    lap_a: int
    lap_b: int
    time_delta: float          # B − A; positive means A was faster
    sector_deltas: list[float]


def compare_laps(analysis: SessionLapAnalysis,
                 lap_a: int, lap_b: int) -> Optional[LapComparison]:
    a = next((lp for lp in analysis.laps if lp.lap == lap_a), None)
    b = next((lp for lp in analysis.laps if lp.lap == lap_b), None)
    if a is None or b is None:
        return None
    sec_a = {s.sector: s.time for s in a.sectors}
    sec_b = {s.sector: s.time for s in b.sectors}
    sector_deltas = []
    for s in sorted(set(sec_a) | set(sec_b)):
        sector_deltas.append((sec_b.get(s, 0.0)) - (sec_a.get(s, 0.0)))
    return LapComparison(
        lap_a=lap_a, lap_b=lap_b,
        time_delta=b.lap_time - a.lap_time,
        sector_deltas=sector_deltas,
    )
