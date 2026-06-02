"""HealthSupervisor — the long-running task that ties Stage 5C together.

Loop every `tick_s`:

    snap = metrics.snapshot()        # collect from psutil/broadcaster/CAN/…
    transitions = rules.evaluate(snap)
    alerts = await alerts.handle(transitions)
    wd_state = await watchdog.tick(snap.last_sample_age_s, alerts.active)
    snap.fail_safe = wd_state.fail_safe
    await manager.broadcast("health", snap.as_dict())

That's it. The dashboard subscribes to `/ws/health` for snapshots and
`/ws/alerts` for state-change events; REST endpoints offer the same
data without WS.
"""

from __future__ import annotations
import asyncio
import logging
import os
from typing import Any, Optional

from backend.database.repository import TelemetryRepository
from backend.websocket.manager import ConnectionManager
from backend.websocket.server import TelemetryBroadcaster
from .alerts import (
    AlertManager, FileSink, LogSink, WebSocketSink, WebhookSink,
)
from .metrics import CHANNEL_HEALTH, HealthMetrics
from .rules import RuleEngine, default_rules
from .schema import HealthSnapshot
from .watchdog import Watchdog

log = logging.getLogger(__name__)


class HealthSupervisor:
    """Owns the metrics collector, rule engine, alert manager, watchdog,
    and the periodic loop that drives them all."""

    def __init__(self,
                 broadcaster: TelemetryBroadcaster,
                 manager: ConnectionManager,
                 store: TelemetryRepository,
                 *,
                 tick_s: float = 1.0,
                 alert_log_path: Optional[str] = None,
                 alert_webhook_url: Optional[str] = None,
                 install_default_rules: bool = True,
                 ) -> None:
        self.broadcaster = broadcaster
        self.manager = manager
        self.store = store
        self.tick_s = tick_s

        self.metrics = HealthMetrics(broadcaster, manager, store)
        self.rules = RuleEngine()
        if install_default_rules:
            for r in default_rules():
                self.rules.register(r)
        self.alerts = AlertManager()
        self.alerts.add_sink(LogSink())
        self.alerts.add_sink(WebSocketSink(manager))
        if alert_log_path:
            self.alerts.add_sink(FileSink(alert_log_path))
        if alert_webhook_url:
            self.alerts.add_sink(WebhookSink(alert_webhook_url))
        self.watchdog = Watchdog(broadcaster, manager)

        self._last_snapshot: Optional[HealthSnapshot] = None
        self._task: Optional[asyncio.Task[None]] = None
        self._stop = asyncio.Event()

    # ---- public ----
    def attach_can(self, can_router) -> None:
        if can_router is not None:
            self.metrics.attach_can(can_router)

    def inject(self, **kwargs: Any) -> None:
        """Push external metrics into the next snapshot."""
        self.metrics.inject(**kwargs)

    @property
    def last_snapshot(self) -> Optional[HealthSnapshot]:
        return self._last_snapshot

    # ---- lifecycle ----
    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run(),
                                          name="health-supervisor")
        log.info("HealthSupervisor started tick=%.1fs", self.tick_s)

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):    # noqa: BLE001
                pass
            self._task = None
        log.info("HealthSupervisor stopped")

    # ---- loop ----
    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self._tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:                              # noqa: BLE001
                log.exception("HealthSupervisor tick failed")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.tick_s)
            except asyncio.TimeoutError:
                pass

    async def _tick_once(self) -> HealthSnapshot:
        snap = self.metrics.snapshot()
        transitions = self.rules.evaluate(snap)
        await self.alerts.handle(transitions)
        wd_state = await self.watchdog.tick(
            last_sample_age_s=snap.last_sample_age_s,
            active_alerts=self.alerts.active_alerts(),
        )
        snap.fail_safe = wd_state.fail_safe
        await self.manager.broadcast(CHANNEL_HEALTH, snap.as_dict())
        self._last_snapshot = snap
        return snap


# ---------- helpers exposed to the API layer ----------

def configure_from_env(env: Optional[dict[str, str]] = None) -> dict[str, Any]:
    """Pull HealthSupervisor kwargs from env. Used by app.py."""
    env = env if env is not None else os.environ
    return {
        "tick_s": float(env.get("HEALTH_TICK_S", "1.0")),
        "alert_log_path": env.get("HEALTH_ALERT_LOG"),
        "alert_webhook_url": env.get("HEALTH_ALERT_WEBHOOK"),
    }
