"""CAN bus REST + WebSocket endpoints (Stage 5A).

    GET  /can/status   bus state, frame counters, last sample ts
    GET  /can/dbc      full DBC dump (messages + signals)
    POST /can/start    (re)start the router if it was stopped
    POST /can/stop     gracefully stop the router
    WS   /ws/can       live decoded frame feed

The router is provisioned (or not) in app.py based on `CAN_BUS_SPEC`.
When the router is None (CAN feature disabled) the REST endpoints
return 503 so the dashboard's CAN tab can render a sensible empty state.
"""

from __future__ import annotations
from dataclasses import asdict
from typing import Any, Optional

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from backend.websocket.manager import ConnectionManager
from backend.can.router import CANRouter, CHANNEL_CAN


def build_can_router(manager: ConnectionManager,
                      router: Optional[CANRouter]) -> APIRouter:
    api = APIRouter()

    @api.get("/can/status")
    def can_status() -> dict[str, Any]:
        if router is None:
            raise HTTPException(503, "CAN feature disabled "
                                       "(set CAN_BUS_SPEC env var)")
        return asdict(router.status())

    @api.get("/can/dbc")
    def can_dbc() -> dict[str, Any]:
        if router is None:
            raise HTTPException(503, "CAN feature disabled")
        return router.describe_bus()

    @api.post("/can/start")
    async def can_start() -> dict[str, Any]:
        if router is None:
            raise HTTPException(503, "CAN feature disabled")
        await router.start()
        return asdict(router.status())

    @api.post("/can/stop")
    async def can_stop() -> dict[str, Any]:
        if router is None:
            raise HTTPException(503, "CAN feature disabled")
        await router.stop()
        return asdict(router.status())

    @api.websocket("/ws/can")
    async def ws_can(websocket: WebSocket) -> None:
        await manager.connect(websocket, CHANNEL_CAN)
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            await manager.disconnect(websocket, CHANNEL_CAN)

    return api
