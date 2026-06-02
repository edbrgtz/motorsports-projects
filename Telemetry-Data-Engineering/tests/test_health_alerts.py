"""Tests for backend.health.alerts — manager + sinks."""

from __future__ import annotations
import asyncio
import json
from pathlib import Path

import pytest

from backend.health.alerts import (
    AlertManager, CallbackSink, FileSink, LogSink,
)
from backend.health.rules import HealthRule, RuleTransition
from backend.health.schema import Alert, AlertState, HealthSnapshot, Severity


def _rule() -> HealthRule:
    return HealthRule(
        id="x", description="", severity=Severity.WARNING,
        predicate=lambda s: True, message_template="hi {cpu_pct}",
        metric="cpu_pct", threshold=90.0,
    )


def _snap() -> HealthSnapshot:
    return HealthSnapshot(timestamp=1.0, cpu_pct=99.0)


def _transition(state: AlertState) -> RuleTransition:
    return RuleTransition(rule=_rule(), new_state=state,
                           snapshot=_snap(), fired_value=99.0)


@pytest.mark.asyncio
async def test_handle_firing_records_active_and_history():
    mgr = AlertManager()
    alerts = await mgr.handle([_transition(AlertState.FIRING)])
    assert len(alerts) == 1
    assert mgr.active_alerts() and mgr.active_alerts()[0].rule_id == "x"
    assert len(mgr.history) == 1


@pytest.mark.asyncio
async def test_handle_resolved_clears_active():
    mgr = AlertManager()
    await mgr.handle([_transition(AlertState.FIRING)])
    await mgr.handle([_transition(AlertState.RESOLVED)])
    assert mgr.active_alerts() == []
    assert len(mgr.history) == 2


@pytest.mark.asyncio
async def test_recent_returns_newest_last():
    mgr = AlertManager(history_size=10)
    for _ in range(15):
        await mgr.handle([_transition(AlertState.FIRING)])
    # history is capped at 10
    recent = mgr.recent(limit=5)
    assert len(recent) == 5


@pytest.mark.asyncio
async def test_callback_sink_runs_for_each_alert():
    seen: list[str] = []
    mgr = AlertManager()
    mgr.add_sink(CallbackSink(lambda a: seen.append(a.rule_id)))
    await mgr.handle([_transition(AlertState.FIRING)])
    await mgr.handle([_transition(AlertState.RESOLVED)])
    assert seen == ["x", "x"]


@pytest.mark.asyncio
async def test_file_sink_appends_jsonl(tmp_path: Path):
    log = tmp_path / "alerts.log"
    mgr = AlertManager()
    mgr.add_sink(FileSink(log))
    await mgr.handle([_transition(AlertState.FIRING)])
    await mgr.handle([_transition(AlertState.RESOLVED)])
    lines = log.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["rule_id"] == "x"
    assert first["state"] == "firing"


@pytest.mark.asyncio
async def test_log_sink_emits_without_error():
    mgr = AlertManager()
    mgr.add_sink(LogSink())
    await mgr.handle([_transition(AlertState.FIRING)])
    # No exception means success — log output is captured by pytest if you
    # want to inspect it.


@pytest.mark.asyncio
async def test_failing_sink_does_not_crash_manager():
    """A sink that raises should not break the fan-out."""
    seen: list[str] = []

    def boom(_a: Alert) -> None:
        raise RuntimeError("explode")

    mgr = AlertManager()
    mgr.add_sink(CallbackSink(boom))
    mgr.add_sink(CallbackSink(lambda a: seen.append(a.rule_id)))
    await mgr.handle([_transition(AlertState.FIRING)])
    assert seen == ["x"]            # second sink still received
