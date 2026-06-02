"""Session report (Stage 3).

Pulls all four Stage-3 analytics modules together into a single
SessionReport object. Two representations:

  - structured dict (for JSON / Grafana panels / future ML features)
  - markdown (for /sessions/{id}/report.md, copy-paste into post-session
    debriefs and shared internal notes).

Designed so a race engineer can answer "how did the session go?" by
reading one page.
"""

from __future__ import annotations
from dataclasses import asdict, dataclass
from typing import Iterable, Optional

from backend.telemetry.schema import TelemetrySample
from analytics.lap_analysis.lap_summary import (
    SessionLapAnalysis, analyze_session,
)
from analytics.driver.consistency import (
    DriverConsistency, driver_consistency,
)
from analytics.tire_analysis.degradation import (
    TireDegradation, analyze_tire_degradation,
)
from analytics.anomaly_detection.detector import (
    Anomaly, analyze_anomalies,
)


@dataclass
class SessionReport:
    session_id: str
    sample_count: int
    laps: SessionLapAnalysis
    consistency: Optional[DriverConsistency]
    tire: TireDegradation
    anomalies: list[Anomaly]

    def to_dict(self) -> dict:
        d = {
            "session_id": self.session_id,
            "sample_count": self.sample_count,
            "laps": asdict(self.laps),
            "consistency": asdict(self.consistency) if self.consistency else None,
            "tire": asdict(self.tire),
            "anomalies": [a.to_dict() for a in self.anomalies],
        }
        return d


def build_session_report(samples: Iterable[TelemetrySample],
                         *, session_id: str = "") -> SessionReport:
    samples = list(samples)
    lap_analysis = analyze_session(samples, session_id=session_id)
    consistency = driver_consistency(samples, lap_analysis.laps)
    tire = analyze_tire_degradation(lap_analysis.laps)
    anomalies = analyze_anomalies(samples)
    return SessionReport(
        session_id=session_id,
        sample_count=len(samples),
        laps=lap_analysis,
        consistency=consistency,
        tire=tire,
        anomalies=anomalies,
    )


# ---------- markdown rendering ----------

def render_markdown(report: SessionReport) -> str:
    """Render a SessionReport into a debrief-ready markdown page."""
    lines: list[str] = []
    add = lines.append
    add(f"# Session report — `{report.session_id or '(unnamed)'}`")
    add("")
    add(f"_{report.sample_count} samples · "
        f"{len(report.laps.laps)} laps · "
        f"track length ≈ {report.laps.track_length_m:.0f} m_")
    add("")

    # Lap summary
    add("## Laps")
    if not report.laps.laps:
        add("_no completed laps_")
    else:
        add("| Lap | Time (s) | Sectors | Max km/h | Throttle full % | Notes |")
        add("|----:|---------:|---------|---------:|----------------:|-------|")
        for lp in report.laps.laps:
            sec_str = " / ".join(f"{s.time:.2f}" for s in lp.sectors) or "—"
            note = []
            if lp.is_best: note.append("**fastest**")
            if not lp.is_complete: note.append("_in progress_")
            add(f"| {lp.lap} | {lp.lap_time:.3f} | {sec_str} | "
                f"{lp.max_speed_kmh:.1f} | {lp.full_throttle_pct:.1f} | "
                f"{', '.join(note) or ' '} |")
        if report.laps.optimal_lap_time is not None:
            add("")
            add(f"**Optimal lap** (sum of best sectors): "
                f"`{report.laps.optimal_lap_time:.3f} s`  ·  "
                f"Gap from fastest to optimal: "
                f"`{report.laps.gap_to_optimal_s:+.3f} s`")
    add("")

    # Consistency
    add("## Driver consistency")
    if report.consistency is None:
        add("_need at least two complete laps to score consistency_")
    else:
        c = report.consistency
        add(f"- Score: **{c.score} / 100**")
        add(f"- Lap times: μ = `{c.lap_times.mean_lap_time:.3f} s`, "
            f"σ = `{c.lap_times.std_dev:.3f} s`, "
            f"CV = `{c.lap_times.cv_pct:.2f}%`, "
            f"spread = `{c.lap_times.spread:.3f} s`")
        add(f"- Throttle smoothness: avg `|d/dt| = {c.throttle.avg_abs_rate:.2f}/s`  "
            f"(peak {c.throttle.peak_rate:.2f}/s)")
        add(f"- Brake smoothness: avg `|d/dt| = {c.brake.avg_abs_rate:.2f}/s`  "
            f"(peak {c.brake.peak_rate:.2f}/s)")
    add("")

    # Tire degradation
    add("## Tire degradation")
    t = report.tire
    add(f"- Verdict: **{t.verdict}**  (across {t.n_laps_used} laps)")
    if t.laptime_dropoff_per_lap is not None:
        add(f"- Lap-time drop-off: `{t.laptime_dropoff_per_lap:+.3f} s/lap`")
    if t.temp_drift_per_lap is not None:
        add(f"- Peak tire-temp drift: `{t.temp_drift_per_lap:+.2f} °C/lap`")
    add("")

    # Anomalies
    add("## Anomalies")
    if not report.anomalies:
        add("_no anomalies detected_")
    else:
        add(f"_{len(report.anomalies)} flags_")
        add("")
        add("| t (s) | Lap | Channel | Type | Value | Reason |")
        add("|------:|----:|---------|------|------:|--------|")
        for a in report.anomalies[:50]:
            add(f"| {a.timestamp:.2f} | {a.lap} | `{a.channel}` | "
                f"{a.kind} | {a.value:.2f} | {a.reason} |")
        if len(report.anomalies) > 50:
            add(f"_…and {len(report.anomalies) - 50} more_")
    add("")
    return "\n".join(lines)
