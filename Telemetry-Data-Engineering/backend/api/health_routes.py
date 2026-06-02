"""Health monitoring REST + WebSocket endpoints (Stage 5C).

    GET  /health/metrics       latest HealthSnapshot
    GET  /health/rules         registered rules + per-rule state
    GET  /health/alerts        recent alert history (?limit=)
    GET  /health/alerts/active currently-firing alerts
    GET  /health/state         watchdog state (fail_safe etc.)
    POST /health/inject        push external metrics (camera, sensors)
    POST /health/watchdog/reset clear restart counter + fail-safe
    WS   /ws/alerts            alert state-change events
    WS   /ws/health            HealthSnapshot per tick + fail-safe events

Note: the existing `/health` endpoint from Stage 2 (simple liveness
probe) is preserved in `routes.py`. Stage-5C endpoints all sit
underneath `/health/*` (deeper paths).
"""

from __future__ import annotations
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, WebSocket, WebSocketDisconnect

from backend.health.metrics import CHANNEL_ALERTS, CHANNEL_HEALTH
from backend.health.service import HealthSupervisor
from backend.websocket.manager import ConnectionManager


def build_health_router(manager: ConnectionManager,
                         supervisor: HealthSupervisor) -> APIRouter:
    router = APIRouter()

    @router.get("/health/metrics")
    def get_metrics() -> dict[str, Any]:
        snap = supervisor.last_snapshot
        if snap is None:
            raise HTTPException(503, "supervisor has not yet produced a tick")
        return snap.as_dict()

    @router.get("/health/rules")
    def get_rules() -> dict[str, Any]:
        return {"rules": supervisor.rules.describe()}

    @router.get("/health/alerts")
    def get_alerts(limit: int = Query(50, ge=1, le=500)) -> dict[str, Any]:
        items = supervisor.alerts.recent(limit=limit)
        return {"count": len(items),
                "alerts": [a.as_dict() for a in items]}

    @router.get("/health/alerts/active")
    def get_active_alerts() -> dict[str, Any]:
        items = supervisor.alerts.active_alerts()
        return {"count": len(items),
                "alerts": [a.as_dict() for a in items]}

    @router.get("/health/state")
    def get_state() -> dict[str, Any]:
        return supervisor.watchdog.state.as_dict()

    @router.post("/health/inject")
    def post_inject(payload: dict = Body(...)) -> dict[str, Any]:
        """Push external metrics into the next snapshot.

        Body is a flat dict, e.g.
            {"camera_latency_ms": 142.0, "sensor_failures": 1}
        Unknown keys are silently dropped on read; we accept anything.
        """
        supervisor.inject(**payload)
        return {"ok": True, "injected": list(payload.keys())}

    @router.post("/health/watchdog/reset")
    def post_watchdog_reset() -> dict[str, Any]:
        supervisor.watchdog.reset()
        return supervisor.watchdog.state.as_dict()

    @router.websocket("/ws/alerts")
    async def ws_alerts(websocket: WebSocket) -> None:
        await manager.connect(websocket, CHANNEL_ALERTS)
        try:
            for a in supervisor.alerts.recent(limit=20):
                await websocket.send_json(a.as_dict())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket, CHANNEL_ALERTS)

    @router.websocket("/ws/health")
    async def ws_health(websocket: WebSocket) -> None:
        await manager.connect(websocket, CHANNEL_HEALTH)
        try:
            if supervisor.last_snapshot is not None:
                await websocket.send_json(supervisor.last_snapshot.as_dict())
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket, CHANNEL_HEALTH)

    return router
