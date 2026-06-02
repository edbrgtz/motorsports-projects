"""Watchdog + fail-safe state (Stage 5C).

Two responsibilities:

  1. **Heartbeat watcher.** If the broadcaster hasn't emitted a new
     sample for `restart_after_s` and our policy allows a restart,
     stop + start the broadcaster. If it still doesn't tick after a
     restart, we escalate by flipping the `fail_safe` flag.

  2. **Fail-safe state.** When a CRITICAL alert is active OR the
     watchdog has exhausted its restart budget, we publish
     `{fail_safe: true}` on `/ws/health`. The dashboard renders a red
     banner. Downstream consumers (e.g. an autonomy stack reading
     the platform's health channel over WS) can use this as a
     shutdown signal — exactly the contract a real driverless
     vehicle expects.

The watchdog is deliberately *narrow*: it does not try to be
omniscient. It restarts the broadcaster (the one component it can
restart safely) and otherwise reports state. Anything else is the
operator's job — but the alerts table tells them what to look at.
"""

from __future__ import annotations
import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Optional

from backend.websocket.manager import ConnectionManager
from backend.websocket.server import TelemetryBroadcaster
from .metrics import CHANNEL_HEALTH
from .schema import Severity

log = logging.getLogger(__name__)


@dataclass
class WatchdogState:
    fail_safe: bool = False
    last_heartbeat: float = 0.0
    last_restart: float = 0.0
    restarts: int = 0
    active_criticals: int = 0
    reason: str = ""
    history: list[dict] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "fail_safe": self.fail_safe,
            "last_heartbeat": self.last_heartbeat,
            "last_restart": self.last_restart,
            "restarts": self.restarts,
            "active_criticals": self.active_criticals,
            "reason": self.reason,
        }


class Watchdog:
    """Heartbeat watcher + fail-safe state machine."""

    def __init__(self,
                 broadcaster: TelemetryBroadcaster,
                 manager: ConnectionManager,
                 *,
                 stall_threshold_s: float = 2.0,
                 restart_after_s: float = 5.0,
                 max_restarts: int = 3,
                 cooldown_between_restarts_s: float = 30.0) -> None:
        self.broadcaster = broadcaster
        self.manager = manager
        self.stall_threshold_s = stall_threshold_s
        self.restart_after_s = restart_after_s
        self.max_restarts = max_restarts
        self.cooldown_between_restarts_s = cooldown_between_restarts_s
        self.state = WatchdogState()

    # ---- tick ----
    async def tick(self, *, last_sample_age_s: Optional[float],
                    active_alerts: list) -> WatchdogState:
        """Run one watchdog step. Returns the (possibly updated) state."""
        now = time.time()
        if last_sample_age_s is not None and last_sample_age_s <= self.stall_threshold_s:
            self.state.last_heartbeat = now

        # Restart logic: stream went quiet beyond restart_after_s.
        stalled = (last_sample_age_s is not None
                    and last_sample_age_s >= self.restart_after_s)
        if stalled and self._restart_allowed(now):
            await self._attempt_restart(now, reason=(
                f"no sample for {last_sample_age_s:.1f}s"
            ))

        # Fail-safe state machine.
        criticals = [a for a in active_alerts if a.severity is Severity.CRITICAL]
        self.state.active_criticals = len(criticals)
        new_fail_safe = (
            bool(criticals)
            or (stalled and self.state.restarts >= self.max_restarts)
        )
        if new_fail_safe != self.state.fail_safe:
            self.state.fail_safe = new_fail_safe
            self.state.reason = (
                ", ".join(a.rule_id for a in criticals)
                if criticals else "watchdog exhausted restarts"
                if new_fail_safe else "cleared"
            )
            self.state.history.append({
                "timestamp": now,
                "fail_safe": new_fail_safe,
                "reason": self.state.reason,
            })
            await self.manager.broadcast(CHANNEL_HEALTH, self.state.as_dict())
        return self.state

    # ---- restart ----
    def _restart_allowed(self, now: float) -> bool:
        if self.state.restarts >= self.max_restarts:
            return False
        if now - self.state.last_restart < self.cooldown_between_restarts_s:
            return False
        return True

    async def _attempt_restart(self, now: float, *, reason: str) -> None:
        self.state.last_restart = now
        self.state.restarts += 1
        log.warning("watchdog: restarting broadcaster (#%d) — %s",
                     self.state.restarts, reason)
        try:
            await self.broadcaster.stop()
            await asyncio.sleep(0.2)
            await self.broadcaster.start()
            log.info("watchdog: broadcaster restarted")
        except Exception:                                  # noqa: BLE001
            log.exception("watchdog: broadcaster restart failed")

    def reset(self) -> None:
        """Operator reset — clears restart counter + fail-safe."""
        self.state = WatchdogState()
