"""Lap-metric rollups (Stage 4).

Build `LapMetric` rows from cleaned samples by delegating to the
Stage-3 lap analyser — and then persisting them. The dashboard +
Grafana panels read from `lap_metrics` so they don't have to recompute
on every refresh.
"""

from __future__ import annotations
from typing import Iterable

from backend.database.repository import LapMetric, TelemetryRepository
from backend.telemetry.schema import TelemetrySample
from analytics.lap_analysis.lap_summary import analyze_session


def build_lap_metrics(samples: Iterable[TelemetrySample],
                      *, session_id: str,
                      n_sectors: int = 3) -> list[LapMetric]:
    """Compute LapMetric rows from a session's cleaned samples."""
    analysis = analyze_session(list(samples),
                                session_id=session_id,
                                n_sectors=n_sectors)
    out: list[LapMetric] = []
    for lp in analysis.laps:
        secs = {s.sector: s.time for s in lp.sectors}
        out.append(LapMetric(
            session_id=session_id,
            lap=lp.lap,
            lap_time=lp.lap_time,
            sector_1=secs.get(1),
            sector_2=secs.get(2),
            sector_3=secs.get(3),
            max_speed_kmh=lp.max_speed_kmh,
            avg_speed_kmh=lp.avg_speed_kmh,
            max_rpm=lp.max_rpm,
            avg_throttle=lp.avg_throttle,
            avg_brake=lp.avg_brake,
            full_throttle_pct=lp.full_throttle_pct,
            braking_pct=lp.braking_pct,
            max_tire_temp=lp.max_tire_temp,
            avg_battery_soc=lp.avg_battery_soc,
            distance_m=lp.distance_m,
            samples=lp.samples,
            is_complete=lp.is_complete,
            is_best=lp.is_best,
        ))
    return out


def persist_lap_metrics(repo: TelemetryRepository,
                        rows: Iterable[LapMetric]) -> int:
    """Write LapMetric rows to the repository. Returns number written."""
    return repo.upsert_lap_metrics(rows)
