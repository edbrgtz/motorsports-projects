"""FastAPI app composition (Stage 2).

One process, three responsibilities:

  1. REST API   (sessions, samples, laps, live snapshot)
  2. WebSocket  (/ws/telemetry + /ws/lap-delta live stream)
  3. Background broadcaster pulling from the telemetry generator

The broadcaster + SQLite store are created here and shared with both the
WS endpoints and REST routes. Settings come from env vars so docker-compose
can wire everything up without code changes.

Env vars:
    TELEMETRY_SESSION_ID  default "live"
    TELEMETRY_HZ          default 20.0 (samples per second)
    TELEMETRY_CSV         path to a CSV to replay (optional)
    TELEMETRY_LOOP_LAPS   how many times to replay the CSV per cycle (default 5)
    TELEMETRY_DURATION_S  synthetic-mode duration in seconds (default 60)
    TELEMETRY_DB          path to SQLite file (default data/telemetry.db)
"""

from __future__ import annotations
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from ..database.factory import get_store
from ..database.sqlite_store import SqliteStore
from ..telemetry.schema import SessionInfo
from ..websocket.manager import ConnectionManager
from ..websocket.server import TelemetryBroadcaster, build_router as build_ws_router
from .routes import build_router as build_rest_router

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / "data" / "telemetry.db"
FRONTEND_DIR = REPO_ROOT / "frontend" / "dashboard"


def _env_float(name: str, default: float) -> float:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    try:
        return float(v)
    except ValueError:
        log.warning("invalid %s=%r — using %s", name, v, default)
        return default


def _env_int(name: str, default: int) -> int:
    v = os.environ.get(name)
    if v is None or v == "":
        return default
    try:
        return int(v)
    except ValueError:
        log.warning("invalid %s=%r — using %s", name, v, default)
        return default


def create_app(*,
               db_path: str | Path | None = None,
               db_url: str | None = None,
               session_id: str | None = None,
               hz: float | None = None,
               csv_path: str | Path | None = None,
               loop_laps: int | None = None,
               duration_s: float | None = None,
               autostart: bool = True) -> FastAPI:
    """Application factory. Keyword args override env vars.

    `autostart=False` is useful for tests that drive the broadcaster
    manually rather than letting it run in the background.
    """
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    session_id = session_id or os.environ.get("TELEMETRY_SESSION_ID", "live")
    hz = hz if hz is not None else _env_float("TELEMETRY_HZ", 20.0)
    csv_path = csv_path or os.environ.get("TELEMETRY_CSV") or None
    loop_laps = loop_laps if loop_laps is not None else _env_int("TELEMETRY_LOOP_LAPS", 5)
    duration_s = duration_s if duration_s is not None else _env_float("TELEMETRY_DURATION_S", 60.0)

    # Choose the storage backend. Precedence:
    #   1. explicit kwarg db_url
    #   2. TELEMETRY_DB_URL env var (Postgres / TimescaleDB in docker-compose)
    #   3. explicit kwarg db_path
    #   4. TELEMETRY_DB env var (SQLite, pre-Stage-4 form)
    #   5. DEFAULT_DB local path
    url = db_url or os.environ.get("TELEMETRY_DB_URL")
    if url:
        store = get_store(url)
    else:
        path = Path(db_path or os.environ.get("TELEMETRY_DB") or DEFAULT_DB)
        path.parent.mkdir(parents=True, exist_ok=True)
        store = SqliteStore(path)
    store.upsert_session(SessionInfo(
        session_id=session_id, name="Live Stage-2 broadcast",
        track="(generator)", vehicle="(generator)",
        started_at=0.0,
    ))
    manager = ConnectionManager()
    broadcaster = TelemetryBroadcaster(
        store=store, manager=manager,
        csv_path=csv_path, session_id=session_id,
        hz=hz, loop_laps=loop_laps, duration_s=duration_s,
    )

    # ---- Stage 5A: optional CAN router + virtual-bus publisher ----
    can_router = None
    can_publisher = None
    can_spec = os.environ.get("CAN_BUS_SPEC")
    if can_spec:
        # Lazy import so the project still runs without python-can.
        from backend.can.router import CANRouter
        can_router = CANRouter(
            bus_spec=can_spec, manager=manager, store=store,
            session_id=os.environ.get("CAN_SESSION_ID", session_id + "-can"),
            snapshot_hz=_env_float("CAN_SNAPSHOT_HZ", 20.0),
            persist=os.environ.get("CAN_PERSIST", "1") != "0",
        )
        # Auto-spin up a publisher that drives the same virtual bus
        # from the synthetic generator — turns the demo into an
        # end-to-end CAN path without any hardware.
        if os.environ.get("CAN_DEMO_PUBLISHER", "0") == "1":
            from backend.can.publisher import CANPublisher
            from backend.telemetry.generator import build_stream
            stream = build_stream(
                csv_path=csv_path, session_id=session_id, hz=hz,
                loop_laps=loop_laps, duration_s=duration_s,
            )
            can_publisher = CANPublisher(bus_spec=can_spec, stream=stream)

    # ---- Stage 5C: health supervisor ----
    from backend.health.service import HealthSupervisor, configure_from_env
    supervisor = HealthSupervisor(
        broadcaster=broadcaster, manager=manager, store=store,
        **configure_from_env(),
    )
    supervisor.attach_can(can_router)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if autostart:
            await broadcaster.start()
            if can_router is not None:
                await can_router.start()
            if can_publisher is not None:
                await can_publisher.start()
            await supervisor.start()
        try:
            yield
        finally:
            await supervisor.stop()
            if can_publisher is not None:
                await can_publisher.stop()
            if can_router is not None:
                await can_router.stop()
            await broadcaster.stop()
            store.close()

    app = FastAPI(
        title="Motorsport Telemetry Platform — Stage 2",
        version="0.2.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],          # Stage 2 dev: open. Lock down in prod.
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(build_rest_router(store, broadcaster))
    app.include_router(build_ws_router(manager, broadcaster))

    # Stage 5A: CAN bus REST + WebSocket
    from backend.api.can_routes import build_can_router
    app.include_router(build_can_router(manager, can_router))

    # Stage 5B: predictive analytics + strategy simulator
    from backend.api.predictive_routes import build_predictive_router
    app.include_router(build_predictive_router(store))

    # Stage 5C: health monitoring REST + WebSocket
    from backend.api.health_routes import build_health_router
    app.include_router(build_health_router(manager, supervisor))

    # Stage 6: capstone — unified /status across every prior stage
    from backend.api.status_routes import build_status_router
    app.include_router(build_status_router(
        store=store, broadcaster=broadcaster,
        supervisor=supervisor, can_router=can_router,
    ))

    # Serve the dashboard static files at /dashboard. Send no-cache
    # headers so a code change always shows up on next reload — the
    # alternative is users staring at stale JS after every fix.
    if FRONTEND_DIR.exists():
        class NoCacheStaticFiles(StaticFiles):
            async def get_response(self, path, scope):
                resp = await super().get_response(path, scope)
                resp.headers["Cache-Control"] = "no-store, must-revalidate"
                resp.headers["Pragma"] = "no-cache"
                resp.headers["Expires"] = "0"
                return resp

        app.mount("/dashboard",
                  NoCacheStaticFiles(directory=str(FRONTEND_DIR), html=True),
                  name="dashboard")

    # Stash shared objects so tests / introspection can reach them.
    app.state.store = store
    app.state.manager = manager
    app.state.broadcaster = broadcaster
    app.state.can_router = can_router
    app.state.can_publisher = can_publisher
    app.state.health = supervisor

    return app


# Module-level app for `uvicorn backend.api.app:app`
app = create_app()
