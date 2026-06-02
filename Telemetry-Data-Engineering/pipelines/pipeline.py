"""End-to-end pipeline orchestrator (Stage 4).

One callable that runs the four production stages in order:

    samples  →  CLEAN  →  PROCESS  →  STORE  →  PipelineRun

Used by:
  - REST `POST /pipelines/run` (re-process an existing session)
  - REST `POST /ingest/csv` (upload + ingest + run)
  - Airflow nightly DAG (batch re-process)
  - The live broadcaster could call this periodically; currently the
    live path persists raw samples only and reprocessing happens on
    demand.

The pipeline records its work into `ingest_runs` so the operator can
look at the run history and answer "did the 03:00 batch finish on time?".
"""

from __future__ import annotations
import logging
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Optional, Union

from backend.database.repository import (
    IngestRun, LapMetric, SessionEvent, TelemetryRepository,
)
from backend.telemetry.schema import SessionInfo, TelemetrySample
from pipelines.cleaning.cleaner import clean_samples, CleaningStats
from pipelines.processing.rollups import build_lap_metrics
from pipelines.processing.events import detect_events

log = logging.getLogger(__name__)


@dataclass
class PipelineRun:
    """Outcome of one pipeline invocation."""
    run_id: Optional[int]
    session_id: str
    source: str
    started_at: float
    finished_at: float
    status: str
    n_samples_in: int
    n_samples_out: int
    n_lap_metrics: int
    n_events: int
    cleaning: CleaningStats = field(default_factory=CleaningStats)
    error: Optional[str] = None

    def as_dict(self) -> dict:
        d = asdict(self)
        d["cleaning"] = self.cleaning.as_dict()
        return d


def run_pipeline(repo: TelemetryRepository,
                 samples: Iterable[TelemetrySample],
                 *, session_id: str, source: str,
                 persist_raw: bool = True,
                 n_sectors: int = 3,
                 record_run: bool = True,
                 ) -> PipelineRun:
    """Run the full pipeline on `samples`.

    Args:
      persist_raw: write the cleaned samples to the `samples` table.
        Set to False if the caller has already persisted the raw stream
        (e.g. the live broadcaster) and only wants the rollups refreshed.
      n_sectors: sectorisation granularity for lap-metric rollups.
      record_run: write provenance into `ingest_runs`.
    """
    samples = list(samples)
    n_in = len(samples)
    started = time.time()
    run_id: Optional[int] = None

    if record_run:
        run_id = repo.start_ingest_run(IngestRun(
            session_id=session_id, source=source,
            started_at=started, status="running",
            n_samples_in=n_in,
        ))

    try:
        # Ensure the session row exists so foreign downstream queries work.
        if repo.get_session(session_id) is None:
            repo.upsert_session(SessionInfo(
                session_id=session_id, name="", track="", vehicle="",
                started_at=started,
            ))

        # CLEAN ------------------------------------------------------------
        cleaned, stats = clean_samples(samples)
        # Re-stamp the cleaned samples with the caller's session_id so
        # CSV uploads land in the requested session regardless of what
        # the source file said.
        for s in cleaned:
            if s.session_id != session_id:
                s.session_id = session_id
        n_out = len(cleaned)

        # STORE raw cleaned samples ---------------------------------------
        if persist_raw and cleaned:
            repo.append_many(cleaned)

        # PROCESS — lap metrics + events ----------------------------------
        lap_rows: list[LapMetric] = build_lap_metrics(
            cleaned, session_id=session_id, n_sectors=n_sectors,
        )
        # Mark best lap
        completes = [r for r in lap_rows if r.is_complete]
        if completes:
            best = min(completes, key=lambda r: r.lap_time)
            for r in lap_rows:
                r.is_best = (r is best)

        n_lm = repo.upsert_lap_metrics(lap_rows)

        events: list[SessionEvent] = detect_events(
            cleaned, session_id=session_id, n_sectors=n_sectors,
        )
        n_ev = repo.insert_events(events)

        finished = time.time()
        if record_run and run_id is not None:
            repo.finish_ingest_run(
                run_id, status="ok",
                n_samples_out=n_out, n_lap_metrics=n_lm, n_events=n_ev,
            )
        return PipelineRun(
            run_id=run_id, session_id=session_id, source=source,
            started_at=started, finished_at=finished, status="ok",
            n_samples_in=n_in, n_samples_out=n_out,
            n_lap_metrics=n_lm, n_events=n_ev,
            cleaning=stats,
        )
    except Exception as exc:                 # noqa: BLE001
        log.exception("pipeline failed for session=%s", session_id)
        finished = time.time()
        if record_run and run_id is not None:
            repo.finish_ingest_run(
                run_id, status="failed",
                n_samples_out=0, n_lap_metrics=0, n_events=0,
                notes=str(exc)[:500],
            )
        return PipelineRun(
            run_id=run_id, session_id=session_id, source=source,
            started_at=started, finished_at=finished, status="failed",
            n_samples_in=n_in, n_samples_out=0,
            n_lap_metrics=0, n_events=0,
            cleaning=CleaningStats(n_in=n_in),
            error=str(exc),
        )


def run_pipeline_from_repo(repo: TelemetryRepository,
                            session_id: str,
                            *, source: str = "manual",
                            n_sectors: int = 3) -> PipelineRun:
    """Reprocess a session already in the repo's `samples` table."""
    samples = repo.all_samples(session_id)
    return run_pipeline(
        repo, samples, session_id=session_id, source=source,
        persist_raw=False, n_sectors=n_sectors,
    )
