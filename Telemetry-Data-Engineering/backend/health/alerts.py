"""Alert manager + pluggable sinks (Stage 5C).

An `Alert` is the externally-visible record of a rule transition. The
`AlertManager`:

  - turns rule transitions into Alert objects (FIRING / RESOLVED)
  - keeps a ring buffer of recent history (default 500)
  - tracks currently-firing alerts so the dashboard can show them
  - fans out to every registered `AlertSink` (in-memory log, log
    file, webhook POST, WebSocket fan-out, custom)

Sinks are intentionally cheap. A failing webhook should *not* crash
the supervisor; we log + carry on.
"""

from __future__ import annotations
import asyncio
import json
import logging
from collections import deque
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import httpx

from backend.websocket.manager import ConnectionManager
from .metrics import CHANNEL_ALERTS
from .rules import RuleTransition
from .schema import Alert, AlertState

log = logging.getLogger(__name__)


# ---------- sinks ----------

class AlertSink:
    """Override `emit` to deliver the alert somewhere."""

    async def emit(self, alert: Alert) -> None:    # pragma: no cover - interface
        raise NotImplementedError


class LogSink(AlertSink):
    """Just log it — handy for systemd / docker-compose journals."""

    def __init__(self, logger: Optional[logging.Logger] = None) -> None:
        self.log = logger or log

    async def emit(self, alert: Alert) -> None:
        levels = {"info": logging.INFO,
                  "warning": logging.WARNING,
                  "critical": logging.ERROR}
        lvl = levels.get(alert.severity.value, logging.INFO)
        self.log.log(lvl, "ALERT %s %s %s — %s",
                     alert.state.value.upper(), alert.severity.value,
                     alert.rule_id, alert.message)


class FileSink(AlertSink):
    """Append every alert as JSONL to a file. Cheap audit trail."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    async def emit(self, alert: Alert) -> None:
        line = json.dumps(alert.as_dict(), default=str)
        async with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
            except OSError:
                log.exception("FileSink write failed: %s", self.path)


class WebhookSink(AlertSink):
    """POST the alert as JSON to a configured URL.

    Tolerant of slow + failing endpoints — uses a short timeout and
    swallows errors so the supervisor doesn't stall on a flaky
    webhook receiver.
    """

    def __init__(self, url: str, *, timeout_s: float = 3.0,
                 headers: Optional[dict[str, str]] = None) -> None:
        self.url = url
        self.timeout_s = timeout_s
        self.headers = headers or {"Content-Type": "application/json"}

    async def emit(self, alert: Alert) -> None:
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                await client.post(self.url, json=alert.as_dict(),
                                   headers=self.headers)
        except Exception:                                  # noqa: BLE001
            log.warning("webhook POST to %s failed", self.url, exc_info=True)


class WebSocketSink(AlertSink):
    """Broadcast alerts to /ws/alerts subscribers via the ConnectionManager."""

    def __init__(self, manager: ConnectionManager) -> None:
        self.manager = manager

    async def emit(self, alert: Alert) -> None:
        await self.manager.broadcast(CHANNEL_ALERTS, alert.as_dict())


class CallbackSink(AlertSink):
    """Run an arbitrary async callable per alert. Used by the watchdog."""

    def __init__(self, fn: Callable[[Alert], Any]) -> None:
        self.fn = fn

    async def emit(self, alert: Alert) -> None:
        try:
            result = self.fn(alert)
            if asyncio.iscoroutine(result):
                await result
        except Exception:                                  # noqa: BLE001
            log.exception("CallbackSink failed")


# ---------- manager ----------

class AlertManager:
    """State + history + sink fan-out."""

    def __init__(self, *, history_size: int = 500) -> None:
        self.history: deque[Alert] = deque(maxlen=history_size)
        self.active: dict[str, Alert] = {}          # rule_id → current Alert
        self.sinks: list[AlertSink] = []

    def add_sink(self, sink: AlertSink) -> None:
        self.sinks.append(sink)

    async def handle(self, transitions: Iterable[RuleTransition]) -> list[Alert]:
        emitted: list[Alert] = []
        for t in transitions:
            alert = Alert(
                rule_id=t.rule.id,
                severity=t.rule.severity,
                state=t.new_state,
                message=t.message(),
                timestamp=t.snapshot.timestamp,
                value=t.fired_value,
                metric=t.rule.metric,
                threshold=t.rule.threshold,
            )
            self.history.append(alert)
            if alert.state is AlertState.FIRING:
                self.active[alert.rule_id] = alert
            else:
                self.active.pop(alert.rule_id, None)
            emitted.append(alert)
            await self._fan_out(alert)
        return emitted

    async def _fan_out(self, alert: Alert) -> None:
        if not self.sinks:
            return
        await asyncio.gather(
            *(s.emit(alert) for s in self.sinks),
            return_exceptions=True,
        )

    def recent(self, *, limit: int = 50) -> list[Alert]:
        """Latest N alerts, newest last."""
        if limit >= len(self.history):
            return list(self.history)
        return list(self.history)[-limit:]

    def active_alerts(self) -> list[Alert]:
        return list(self.active.values())
