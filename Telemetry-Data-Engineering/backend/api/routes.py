"""REST endpoints (Stage 2 / 3 / 4).

These complement the WebSocket stream: WS is for live, REST is for
querying state and triggering pipeline runs.

    GET  /health                                → service health probe
    GET  /live                                  → snapshot of the latest live sample
    GET  /sessions                              → list known sessions
    GET  /sessions/{sid}                        → metadata for one session
    GET  /sessions/{sid}/samples                → recent samples (?limit=N)
    GET  /sessions/{sid}/laps                   → completed laps + their times
    GET  /sessions/{sid}/analytics/laps         → Stage-3 lap analysis (sectors)
    GET  /sessions/{sid}/analytics/consistency  → driver consistency metrics
    GET  /sessions/{sid}/analytics/tire         → tire degradation analysis
    GET  /sessions/{sid}/analytics/anomalies    → batch anomaly scan
    GET  /sessions/{sid}/analytics/compare      → ?a=N&b=M lap comparison
    GET  /sessions/{sid}/report                 → full session report (JSON)
    GET  /sessions/{sid}/report.md              → full session report (markdown)
    GET  /live/anomalies                        → recent anomalies (live buffer)

    -- Stage 4 (pipelines) --
    GET  /sessions/{sid}/lap-metrics            → materialised lap_metrics rows
    GET  /sessions/{sid}/events                 → detected session_events
    POST /pipelines/run?session_id=X            → reprocess a session
    POST /ingest/csv                            → multipart CSV upload + ingest
    GET  /pipelines/runs                        → ingest_runs provenance history
"""

from __future__ import annotations
import time
from collections import defaultdict
from dataclasses import asdict
from typing import Optional

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse

from ..database.repository import TelemetryRepository
from ..telemetry.schema import SessionInfo, TelemetrySample
from ..websocket.server import TelemetryBroadcaster
from analytics.lap_analysis.lap_summary import analyze_session, compare_laps
from analytics.driver.consistency import driver_consistency
from analytics.tire_analysis.degradation import analyze_tire_degradation
from analytics.anomaly_detection.detector import analyze_anomalies
from analytics.reports.session_report import build_session_report, render_markdown
from pipelines.ingestion.csv_ingest import ingest_csv
from pipelines.pipeline import run_pipeline, run_pipeline_from_repo


def _load_or_404(store: TelemetryRepository,
                  sid: str) -> list[TelemetrySample]:
    if store.get_session(sid) is None:
        raise HTTPException(404, f"unknown session {sid!r}")
    return store.all_samples(sid)


def build_router(store: TelemetryRepository,
                 broadcaster: TelemetryBroadcaster) -> APIRouter:
    router = APIRouter()

    @router.get("/health")
    def health() -> dict:
        return {
            "status": "ok",
            "session": broadcaster.session_id,
            "samples_streamed": broadcaster.sample_count,
            "stream_running": broadcaster.last_sample is not None,
        }

    @router.get("/live")
    def live() -> dict:
        s = broadcaster.last_sample
        d = broadcaster.last_delta
        if s is None:
            raise HTTPException(503, "no live samples yet")
        return {
            "sample": s.model_dump(exclude_none=False) | {"speed_kmh": s.speed_kmh},
            "delta": (
                None if d is None or d.delta is None
                else {
                    "delta": d.delta,
                    "lap": d.lap,
                    "reference_lap": d.reference_lap,
                    "reference_lap_time": d.reference_lap_time,
                }
            ),
        }

    @router.get("/sessions", response_model=list[SessionInfo])
    def list_sessions() -> list[SessionInfo]:
        return store.list_sessions()

    @router.get("/sessions/{sid}", response_model=SessionInfo)
    def get_session(sid: str) -> SessionInfo:
        info = store.get_session(sid)
        if info is None:
            raise HTTPException(404, f"unknown session {sid!r}")
        return info

    @router.get("/sessions/{sid}/samples", response_model=list[TelemetrySample])
    def get_samples(sid: str,
                    limit: int = Query(1000, ge=1, le=100_000)
                    ) -> list[TelemetrySample]:
        if store.get_session(sid) is None:
            raise HTTPException(404, f"unknown session {sid!r}")
        return store.recent_samples(sid, limit=limit)

    @router.get("/sessions/{sid}/laps")
    def get_laps(sid: str) -> dict:
        """Aggregate samples by lap and report lap time + sample count."""
        if store.get_session(sid) is None:
            raise HTTPException(404, f"unknown session {sid!r}")
        samples = store.all_samples(sid)
        per_lap: dict[int, list[TelemetrySample]] = defaultdict(list)
        for s in samples:
            per_lap[s.lap].append(s)
        laps = []
        for lap_num in sorted(per_lap):
            ss = per_lap[lap_num]
            t0 = ss[0].timestamp
            t1 = ss[-1].timestamp
            laps.append({
                "lap": lap_num,
                "samples": len(ss),
                "elapsed": t1 - t0,
                "max_speed": max(x.speed for x in ss),
                "max_speed_kmh": max(x.speed for x in ss) * 3.6,
            })
        best: Optional[dict] = None
        if laps:
            best = min(laps, key=lambda lp: lp["elapsed"])
        return {"session_id": sid, "laps": laps, "best": best}

    # -------- Stage 3 analytics surface --------

    @router.get("/sessions/{sid}/analytics/laps")
    def analytics_laps(sid: str,
                       sectors: int = Query(3, ge=1, le=10)) -> dict:
        samples = _load_or_404(store, sid)
        return asdict(analyze_session(samples, session_id=sid,
                                      n_sectors=sectors))

    @router.get("/sessions/{sid}/analytics/consistency")
    def analytics_consistency(sid: str) -> dict:
        samples = _load_or_404(store, sid)
        analysis = analyze_session(samples, session_id=sid)
        result = driver_consistency(samples, analysis.laps)
        if result is None:
            raise HTTPException(
                422, "need at least two complete laps to score consistency",
            )
        return asdict(result)

    @router.get("/sessions/{sid}/analytics/tire")
    def analytics_tire(sid: str) -> dict:
        samples = _load_or_404(store, sid)
        analysis = analyze_session(samples, session_id=sid)
        return asdict(analyze_tire_degradation(analysis.laps))

    @router.get("/sessions/{sid}/analytics/anomalies")
    def analytics_anomalies(sid: str,
                            z_threshold: float = Query(6.0, ge=1.0, le=20.0),
                            window: int = Query(20, ge=2, le=500),
                            ) -> dict:
        samples = _load_or_404(store, sid)
        anomalies = analyze_anomalies(
            samples, z_threshold=z_threshold, window=window,
        )
        return {
            "session_id": sid,
            "z_threshold": z_threshold, "window": window,
            "count": len(anomalies),
            "anomalies": [a.to_dict() for a in anomalies],
        }

    @router.get("/sessions/{sid}/analytics/compare")
    def analytics_compare(sid: str,
                          a: int = Query(..., description="first lap number"),
                          b: int = Query(..., description="second lap number"),
                          ) -> dict:
        samples = _load_or_404(store, sid)
        analysis = analyze_session(samples, session_id=sid)
        cmp = compare_laps(analysis, a, b)
        if cmp is None:
            raise HTTPException(404, f"laps {a} or {b} not in session")
        return asdict(cmp)

    @router.get("/sessions/{sid}/report")
    def session_report(sid: str) -> dict:
        samples = _load_or_404(store, sid)
        return build_session_report(samples, session_id=sid).to_dict()

    @router.get("/sessions/{sid}/report.md",
                response_class=PlainTextResponse)
    def session_report_md(sid: str) -> str:
        samples = _load_or_404(store, sid)
        return render_markdown(build_session_report(samples, session_id=sid))

    @router.get("/live/anomalies")
    def live_anomalies(limit: int = Query(50, ge=1, le=500)) -> dict:
        items = broadcaster.recent_anomalies[-limit:]
        return {
            "count": len(items),
            "anomalies": [a.to_dict() for a in items],
        }

    # -------- Stage 4: pipelines + materialised outputs --------

    @router.get("/sessions/{sid}/lap-metrics")
    def get_lap_metrics(sid: str) -> dict:
        if store.get_session(sid) is None:
            raise HTTPException(404, f"unknown session {sid!r}")
        rows = store.list_lap_metrics(sid)
        return {"session_id": sid, "count": len(rows),
                "lap_metrics": [asdict(r) for r in rows]}

    @router.get("/sessions/{sid}/events")
    def get_events(sid: str,
                   kind: Optional[str] = Query(None,
                       description="filter by event kind"),
                   ) -> dict:
        if store.get_session(sid) is None:
            raise HTTPException(404, f"unknown session {sid!r}")
        rows = store.list_events(sid, kind=kind)
        return {"session_id": sid, "count": len(rows),
                "events": [asdict(r) for r in rows]}

    @router.post("/pipelines/run")
    def post_pipelines_run(session_id: str = Query(...),
                            n_sectors: int = Query(3, ge=1, le=10),
                            ) -> dict:
        if store.get_session(session_id) is None:
            raise HTTPException(404, f"unknown session {session_id!r}")
        result = run_pipeline_from_repo(
            store, session_id, source="rest:pipelines/run",
            n_sectors=n_sectors,
        )
        return result.as_dict()

    @router.post("/ingest/csv")
    async def post_ingest_csv(
        file: UploadFile = File(..., description="CSV file"),
        session_id: str = Query(..., description="session id to ingest into"),
        run_pipeline_flag: bool = Query(True,
            description="run cleaning + processing after ingest"),
    ) -> dict:
        content = await file.read()
        try:
            raw_samples = ingest_csv(content, session_id=session_id)
        except Exception as exc:                          # noqa: BLE001
            raise HTTPException(400, f"CSV parse failed: {exc}") from exc
        if not raw_samples:
            raise HTTPException(400, "no usable rows in CSV")
        # Ensure the session row exists with sensible defaults.
        if store.get_session(session_id) is None:
            store.upsert_session(SessionInfo(
                session_id=session_id, name=f"csv:{file.filename or ''}",
                track="", vehicle="", started_at=time.time(),
            ))
        if run_pipeline_flag:
            result = run_pipeline(
                store, raw_samples,
                session_id=session_id,
                source=f"csv:{file.filename or '(stream)'}",
            )
            return result.as_dict()
        # Just store the raw, skipping pipeline.
        store.append_many(raw_samples)
        return {
            "session_id": session_id,
            "source": f"csv:{file.filename or ''}",
            "n_samples_in": len(raw_samples),
            "n_samples_out": len(raw_samples),
            "pipeline": "skipped",
        }

    @router.get("/pipelines/runs")
    def list_pipeline_runs(limit: int = Query(50, ge=1, le=500)) -> dict:
        rows = store.list_ingest_runs(limit=limit)
        return {"count": len(rows), "runs": [asdict(r) for r in rows]}

    @router.post("/ingest/fastf1")
    def post_ingest_fastf1(
        year: int = Query(..., description="e.g. 2023"),
        gp: str = Query(..., description="e.g. Monza, Spa, Bahrain"),
        session: str = Query("Q",
            pattern="^(FP[123]|Q|SQ|S|R)$",
            description="FP1 / FP2 / FP3 / Q / SQ / S / R"),
        driver: str = Query(..., min_length=3, max_length=3,
            description="3-letter code: VER, HAM, LEC, …"),
        laps: str = Query("quick",
            description=(
                "'fastest' = pole lap only; "
                "'quick' = all valid timed laps (default — drops in/out laps); "
                "'all' = literally every lap including pit times; "
                "or a comma list e.g. 12,13,14"
            )),
        run_pipeline_flag: bool = Query(True),
    ) -> dict:
        """Ingest a FastF1 session directly. Caches to data/fastf1-cache
        so repeat calls don't re-hit the FIA servers."""
        from pipelines.ingestion.fastf1_ingest import (
            load_fastf1_session, session_id_for,
        )
        norm = laps.lower()
        if norm == "fastest":
            laps_arg = None
        elif norm in ("quick", "all"):
            laps_arg = norm
        else:
            try:
                laps_arg = [int(x) for x in laps.split(",")]
            except ValueError as exc:
                raise HTTPException(400, f"bad laps spec: {exc}") from exc

        try:
            samples, sid = load_fastf1_session(
                year=year, gp=gp, session=session,
                driver=driver, laps=laps_arg,
            )
        except Exception as exc:                       # noqa: BLE001
            raise HTTPException(502, f"FastF1 load failed: {exc}") from exc
        if not samples:
            raise HTTPException(422, "no telemetry samples in that session")

        if store.get_session(sid) is None:
            store.upsert_session(SessionInfo(
                session_id=sid,
                name=f"FastF1 {year} {gp} {session} {driver.upper()}",
                track=gp, vehicle=driver.upper(),
                started_at=time.time(),
            ))

        if run_pipeline_flag:
            from pipelines.pipeline import run_pipeline
            result = run_pipeline(
                store, samples, session_id=sid,
                source=f"fastf1:{year}:{gp}:{session}:{driver.upper()}",
            )
            return result.as_dict() | {
                "session_id": sid,
                "report_url": f"/sessions/{sid}/report.md",
            }
        store.append_many(samples)
        return {
            "session_id": sid,
            "source": f"fastf1:{year}:{gp}:{session}:{driver.upper()}",
            "n_samples_in": len(samples),
            "n_samples_out": len(samples),
            "pipeline": "skipped",
        }

    @router.post("/broadcast/replay/fastf1")
    async def post_broadcast_replay_fastf1(
        year: int = Query(...),
        gp: str = Query(...),
        session: str = Query("Q",
            pattern="^(FP[123]|Q|SQ|S|R)$"),
        driver: str = Query(..., min_length=3, max_length=3),
        laps: str = Query("fastest",
            description="'fastest' | 'quick' | 'all' | comma list"),
        pace: float = Query(1.0, ge=0.1, le=20.0,
            description="1.0 = real time, 2.0 = double speed"),
        restart_synthetic: bool = Query(True),
    ) -> dict:
        """Pause the synthetic generator and play a FastF1 session
        through the live broadcaster in real time. The /ws/telemetry
        stream now carries Verstappen, Hamilton, whoever — *as if it
        were happening now*. The dashboard's Live tab will reflect it
        immediately."""
        from pipelines.ingestion.fastf1_ingest import load_fastf1_session

        norm = laps.lower()
        laps_arg = (None if norm == "fastest"
                     else norm if norm in ("quick", "all")
                     else [int(x) for x in laps.split(",")])
        try:
            samples, sid = load_fastf1_session(
                year=year, gp=gp, session=session,
                driver=driver, laps=laps_arg,
            )
        except Exception as exc:                       # noqa: BLE001
            raise HTTPException(502, f"FastF1 load failed: {exc}") from exc
        if not samples:
            raise HTTPException(422, "no telemetry samples in that session")

        # Re-stamp samples with broadcaster's session id so /ws clients
        # see a consistent live session id.
        for s in samples:
            s.session_id = broadcaster.session_id

        stats = await broadcaster.replay_samples(
            samples, pace=pace,
            restart_synthetic_after=restart_synthetic,
        )
        return {
            "replayed_session": sid,
            "live_session": broadcaster.session_id,
            **stats,
        }

    return router
