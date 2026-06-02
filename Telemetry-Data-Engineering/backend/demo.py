"""End-to-end demo (Stage 6 capstone).

Exercises every stage without the server:

    1. generator           → synthetic telemetry, N laps
    2. ingestion           → into a SQLite store (one fast path)
    3. pipeline            → clean + lap_metrics + events
    4. analytics + report  → renders a session-report.md to disk
    5. predictive          → trains the 4-model bundle, saves joblib
    6. strategy            → projects a 10-lap plan
    7. health snapshot     → one supervisor tick

Run:

    python -m backend.demo                  # default: 5 laps, ./data/demo
    python -m backend.demo --laps 8 --out /tmp/demo
"""

from __future__ import annotations
import argparse
import asyncio
import json
import logging
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from backend.database.sqlite_store import SqliteStore
from backend.telemetry.generator import synthetic_stream
from backend.telemetry.schema import SessionInfo, TelemetrySample
from pipelines.pipeline import run_pipeline_from_repo
from analytics.lap_analysis.lap_summary import analyze_session
from analytics.predictive.features import (
    build_training_set, latest_feature_row,
)
from analytics.predictive.models import PredictorBundle
from analytics.predictive.strategy import run_strategy
from analytics.reports.session_report import (
    build_session_report, render_markdown,
)

log = logging.getLogger(__name__)


async def _collect_samples(*, laps: int, hz: float, lap_duration_s: float
                            ) -> list[TelemetrySample]:
    """Drive the synthetic stream synchronously for `laps` cycles."""
    samples: list[TelemetrySample] = []
    async for s in synthetic_stream(
        session_id="demo", hz=hz,
        duration_s=lap_duration_s, loop_laps=laps,
    ):
        samples.append(s)
    return samples


def _force_lap_diversity(samples: list[TelemetrySample]) -> None:
    """Apply a small per-lap drift so the predictors have signal to learn:
    each lap loses 0.4 s and warms tires 3 °C — realistic stint shape."""
    for s in samples:
        if s.lap > 1:
            scale = 1.0 + 0.005 * (s.lap - 1)         # slow down 0.5 %/lap
            # Slow down by stretching timestamps within the lap; we keep
            # ordering and lap boundaries intact.
            s.speed = s.speed / scale
        if s.tire_temp_fl is not None:
            s.tire_temp_fl += 3.0 * (s.lap - 1)
            s.tire_temp_fr += 3.0 * (s.lap - 1)
            s.tire_temp_rl += 3.0 * (s.lap - 1)
            s.tire_temp_rr += 3.0 * (s.lap - 1)


def run_demo(*,
             laps: int = 5,
             hz: float = 50.0,
             lap_duration_s: float = 6.0,
             out_dir: Path = Path("data/demo"),
             clean: bool = True,
             ) -> dict[str, Any]:
    """Run the full pipeline. Returns a dict of artefacts the caller can
    JSON-dump for CI / smoke checks."""
    out_dir = Path(out_dir)
    if clean and out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / "demo.db"
    report_path = out_dir / "session-report.md"
    models_dir = out_dir / "models"

    artifacts: dict[str, Any] = {
        "out_dir": str(out_dir),
        "db_path": str(db_path),
        "report_path": str(report_path),
        "models_dir": str(models_dir),
        "started_at": time.time(),
    }

    # ---- 1. generate ----
    log.info("generating %d laps × %.1fs at %.0f Hz",
              laps, lap_duration_s, hz)
    samples = asyncio.run(_collect_samples(
        laps=laps, hz=hz, lap_duration_s=lap_duration_s,
    ))
    _force_lap_diversity(samples)
    artifacts["n_samples_generated"] = len(samples)

    # ---- 2. ingest ----
    store = SqliteStore(db_path)
    store.upsert_session(SessionInfo(
        session_id="demo", name="Stage-6 demo",
        track="(generator)", vehicle="(generator)",
        started_at=time.time(),
    ))
    store.append_many(samples)
    artifacts["n_samples_stored"] = store.sample_count("demo")

    # ---- 3. pipeline ----
    log.info("running pipeline …")
    run = run_pipeline_from_repo(store, "demo", source="demo:cli")
    artifacts["pipeline"] = {
        "status": run.status,
        "n_samples_out": run.n_samples_out,
        "n_lap_metrics": run.n_lap_metrics,
        "n_events": run.n_events,
    }

    # ---- 4. report ----
    log.info("rendering session report …")
    cleaned = store.all_samples("demo")
    report = build_session_report(cleaned, session_id="demo")
    md = render_markdown(report)
    report_path.write_text(md, encoding="utf-8")
    artifacts["report_lines"] = len(md.splitlines())

    # ---- 5. predictive ----
    log.info("training predictive bundle …")
    analysis = analyze_session(cleaned)
    df = build_training_set(analysis.laps)
    bundle = PredictorBundle.empty().fit(df)
    bundle.save(models_dir)
    artifacts["predictive"] = {
        "lap_time": {"n": bundle.lap_time.n_train,
                     "r2": round(bundle.lap_time.r2_train, 3)},
        "tire_life": {"n": bundle.tire_life.n_train,
                      "slope_s_per_lap": round(
                          bundle.tire_life.slope_s_per_lap, 4)},
        "battery": {"n": bundle.battery.n_train,
                    "slope": round(bundle.battery.slope, 5)},
        "overheating": {"n": bundle.overheating.n_train,
                        "r2": round(bundle.overheating.r2_train, 3)},
    }

    # ---- 6. strategy ----
    row = latest_feature_row(analysis.laps)
    if row is not None:
        strat = run_strategy(bundle, row, horizon=10, pit_loss_s=22.0)
        artifacts["strategy"] = {
            "best_pit_lap": strat.best_pit.pit_lap,
            "best_pit_total_s": strat.best_pit.total_time_s,
            "best_energy_mode": strat.best_energy.mode,
            "best_energy_total_s": strat.best_energy.total_time_s,
        }

    # ---- 7. health snapshot ----
    # We don't spin up the full supervisor here — just demonstrate the
    # snapshot shape. The supervisor itself is exercised via the API.
    artifacts["health_metrics_keys_available"] = [
        "camera_latency_ms", "dropped_packets", "sensor_failures",
        "cpu_pct", "gpu_temp_c", "stream_hz", "fail_safe",
    ]

    artifacts["finished_at"] = time.time()
    artifacts["elapsed_s"] = round(
        artifacts["finished_at"] - artifacts["started_at"], 2,
    )

    store.close()
    return artifacts


def _human_summary(artifacts: dict[str, Any]) -> str:
    lines: list[str] = []
    a = artifacts
    lines.append("=" * 60)
    lines.append("Stage-6 demo complete in {:.2f}s".format(a["elapsed_s"]))
    lines.append("=" * 60)
    lines.append(f"  samples generated: {a['n_samples_generated']}")
    lines.append(f"  samples stored:    {a['n_samples_stored']}")
    p = a.get("pipeline", {})
    lines.append(f"  pipeline:          status={p.get('status')} "
                  f"laps={p.get('n_lap_metrics')} events={p.get('n_events')}")
    lines.append(f"  report:            {a['report_path']}")
    if "predictive" in a:
        pr = a["predictive"]
        lines.append(f"  predictive:        lap_time R²={pr['lap_time']['r2']}, "
                      f"tire slope={pr['tire_life']['slope_s_per_lap']}s/lap")
    if "strategy" in a:
        s = a["strategy"]
        lines.append(f"  strategy:          pit={s['best_pit_lap']!s:>5} "
                      f"({s['best_pit_total_s']:.1f}s total)")
        lines.append(f"                     energy={s['best_energy_mode']} "
                      f"({s['best_energy_total_s']:.1f}s)")
    lines.append("=" * 60)
    lines.append("Next steps:")
    lines.append(f"  - read the report: cat {a['report_path']}")
    lines.append(f"  - boot the server: python -m backend "
                  f"--db sqlite:///{a['db_path']}")
    lines.append("  - hit:             curl http://localhost:8000/status")
    return "\n".join(lines)


def main() -> None:
    p = argparse.ArgumentParser(
        description="End-to-end Stage-6 demo of the telemetry platform.",
    )
    p.add_argument("--laps", type=int, default=5)
    p.add_argument("--hz", type=float, default=50.0)
    p.add_argument("--lap-duration-s", type=float, default=6.0)
    p.add_argument("--out", type=Path, default=Path("data/demo"))
    p.add_argument("--keep", action="store_true",
                    help="don't wipe the out dir before running")
    p.add_argument("--json", action="store_true",
                    help="emit artefacts as JSON instead of a human summary")
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    artifacts = run_demo(
        laps=args.laps, hz=args.hz,
        lap_duration_s=args.lap_duration_s,
        out_dir=args.out, clean=not args.keep,
    )
    if args.json:
        print(json.dumps(artifacts, indent=2))
    else:
        print(_human_summary(artifacts))


if __name__ == "__main__":     # pragma: no cover
    main()
