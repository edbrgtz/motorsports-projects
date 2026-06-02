"""Unified platform status (Stage 6 capstone).

One endpoint that answers "is the platform alive and which stages are
operational right now?". Aggregates state from every prior stage:

  Stage 2  broadcaster                  samples_streamed, hz, last_sample
  Stage 3  analytics                    (no runtime state — derived)
  Stage 4  storage + pipelines          sessions count, latest ingest_run
  Stage 5A CAN router                   bus_spec, frames_in, decode_errors
  Stage 5B predictive models            on-disk model bundles
  Stage 5C health supervisor            uptime, fail_safe, active alerts

The dashboard can poll this once per second to drive a single "system
health" indicator; an on-call engineer can curl it to check the rig
on a track day.
"""

from __future__ import annotations
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter

from backend.database.repository import TelemetryRepository
from backend.health.service import HealthSupervisor
from backend.websocket.server import TelemetryBroadcaster

try:
    from analytics.predictive.models import models_dir       # Stage 5B
    _HAVE_PREDICTIVE = True
except Exception:                                            # noqa: BLE001
    models_dir = None                                        # type: ignore
    _HAVE_PREDICTIVE = False


def build_status_router(
    *,
    store: TelemetryRepository,
    broadcaster: TelemetryBroadcaster,
    supervisor: HealthSupervisor,
    can_router: Optional[Any] = None,
) -> APIRouter:
    api = APIRouter()

    @api.get("/status")
    def status() -> dict[str, Any]:
        # ---- Stage 2 ----
        last_sample = broadcaster.last_sample
        stage2 = {
            "samples_streamed": int(broadcaster.sample_count),
            "stream_running": last_sample is not None,
            "session_id": broadcaster.session_id,
            "last_sample_timestamp": (
                last_sample.timestamp if last_sample else None
            ),
        }

        # ---- Stage 4 ----
        try:
            sessions = store.list_sessions()
        except Exception:                                  # noqa: BLE001
            sessions = []
        try:
            runs = store.list_ingest_runs(limit=1)
        except Exception:                                  # noqa: BLE001
            runs = []
        stage4 = {
            "session_count": len(sessions),
            "latest_session": sessions[0].session_id if sessions else None,
            "latest_pipeline_run": (
                {
                    "id": runs[0].id,
                    "session_id": runs[0].session_id,
                    "status": runs[0].status,
                    "source": runs[0].source,
                    "n_samples_out": runs[0].n_samples_out,
                    "n_lap_metrics": runs[0].n_lap_metrics,
                    "n_events": runs[0].n_events,
                } if runs else None
            ),
        }

        # ---- Stage 5A ----
        stage5a: dict[str, Any] = {"enabled": can_router is not None}
        if can_router is not None:
            s = can_router.status()
            stage5a.update({
                "running": s.running,
                "bus_spec": s.bus_spec,
                "frames_in": s.frames_in,
                "samples_emitted": s.samples_emitted,
            })

        # ---- Stage 5B ----
        stage5b: dict[str, Any] = {"available": _HAVE_PREDICTIVE,
                                    "model_bundles": []}
        if _HAVE_PREDICTIVE and models_dir is not None:
            root: Path = models_dir()
            if root.exists():
                stage5b["model_bundles"] = [
                    p.name for p in sorted(root.iterdir()) if p.is_dir()
                ]

        # ---- Stage 5C ----
        snap = supervisor.last_snapshot
        active = supervisor.alerts.active_alerts()
        stage5c = {
            "supervisor_ticking": snap is not None,
            "uptime_s": (snap.uptime_s if snap else 0.0),
            "fail_safe": bool(snap.fail_safe) if snap else False,
            "active_alerts": [
                {"rule_id": a.rule_id,
                 "severity": a.severity.value,
                 "message": a.message}
                for a in active
            ],
            "watchdog_restarts": supervisor.watchdog.state.restarts,
        }

        # ---- top-level rollup ----
        # The platform is "ok" if the broadcaster is running, the
        # supervisor has ticked, and nothing critical is firing.
        overall_ok = (
            stage2["stream_running"]
            and stage5c["supervisor_ticking"]
            and not stage5c["fail_safe"]
            and not any(a["severity"] == "critical"
                        for a in stage5c["active_alerts"])
        )
        return {
            "status": "ok" if overall_ok else "degraded",
            "platform": {
                "telemetry_stream":   stage2,
                "data_pipeline":      stage4,
                "can_bus":            stage5a,
                "predictive_models":  stage5b,
                "health_supervisor":  stage5c,
            },
        }

    return api
