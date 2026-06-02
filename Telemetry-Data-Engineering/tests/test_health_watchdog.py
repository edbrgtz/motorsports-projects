"""Tests for backend.health.watchdog — heartbeat + fail-safe state."""

from __future__ import annotations
import asyncio
from typing import Optional

import pytest

from backend.health.schema import Alert, AlertState, Severity
from backend.health.watchdog import Watchdog
from backend.websocket.manager import ConnectionManager


class _StubBroadcaster:
    """Minimal broadcaster API surface for the watchdog."""

    def __init__(self) -> None:
        self.stop_calls = 0
        self.start_calls = 0

    async def stop(self) -> None:
        self.stop_calls += 1

    async def start(self) -> None:
        self.start_calls += 1


def _crit_alert() -> Alert:
    return Alert(
        rule_id="boom", severity=Severity.CRITICAL,
        state=AlertState.FIRING, message="bad", timestamp=1.0,
    )


@pytest.mark.asyncio
async def test_heartbeat_records_when_stream_fresh():
    br = _StubBroadcaster()
    wd = Watchdog(broadcaster=br, manager=ConnectionManager())
    state = await wd.tick(last_sample_age_s=0.2, active_alerts=[])
    assert state.last_heartbeat > 0
    assert br.start_calls == 0


@pytest.mark.asyncio
async def test_stalled_stream_triggers_restart():
    br = _StubBroadcaster()
    wd = Watchdog(broadcaster=br, manager=ConnectionManager(),
                   restart_after_s=1.0, cooldown_between_restarts_s=0.0,
                   max_restarts=3)
    await wd.tick(last_sample_age_s=5.0, active_alerts=[])
    assert br.stop_calls == 1
    assert br.start_calls == 1
    assert wd.state.restarts == 1


@pytest.mark.asyncio
async def test_restart_budget_exhaustion_enters_fail_safe():
    br = _StubBroadcaster()
    wd = Watchdog(broadcaster=br, manager=ConnectionManager(),
                   restart_after_s=1.0, cooldown_between_restarts_s=0.0,
                   max_restarts=2)
    # Three stalled ticks → 2 restarts, then fail-safe
    for _ in range(3):
        await wd.tick(last_sample_age_s=10.0, active_alerts=[])
    assert wd.state.restarts == 2
    assert wd.state.fail_safe is True


@pytest.mark.asyncio
async def test_critical_alert_triggers_fail_safe_directly():
    br = _StubBroadcaster()
    wd = Watchdog(broadcaster=br, manager=ConnectionManager())
    state = await wd.tick(last_sample_age_s=0.1,
                            active_alerts=[_crit_alert()])
    assert state.fail_safe is True
    assert state.active_criticals == 1


@pytest.mark.asyncio
async def test_clearing_criticals_clears_fail_safe():
    br = _StubBroadcaster()
    wd = Watchdog(broadcaster=br, manager=ConnectionManager())
    await wd.tick(last_sample_age_s=0.1, active_alerts=[_crit_alert()])
    state = await wd.tick(last_sample_age_s=0.1, active_alerts=[])
    assert state.fail_safe is False


@pytest.mark.asyncio
async def test_reset_clears_counters():
    br = _StubBroadcaster()
    wd = Watchdog(broadcaster=br, manager=ConnectionManager(),
                   restart_after_s=1.0, cooldown_between_restarts_s=0.0,
                   max_restarts=2)
    await wd.tick(last_sample_age_s=10.0, active_alerts=[])
    wd.reset()
    assert wd.state.restarts == 0
    assert wd.state.fail_safe is False
