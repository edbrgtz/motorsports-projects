"""Tests for backend.health.rules — predicates, hysteresis, transitions."""

from __future__ import annotations
import time
import pytest

from backend.health.rules import (
    HealthRule, RuleEngine, _gt, _stream_stalled, default_rules,
)
from backend.health.schema import AlertState, HealthSnapshot, Severity


def _snap(t: float = 0.0, **kw) -> HealthSnapshot:
    return HealthSnapshot(timestamp=t, **kw)


def test_rule_fires_after_required_consecutive_true():
    eng = RuleEngine()
    eng.register(HealthRule(
        id="cpu", description="x", severity=Severity.WARNING,
        predicate=_gt("cpu_pct", 90.0), message_template="cpu high",
        metric="cpu_pct", threshold=90.0,
        fire_after=2, clear_after=2, cooldown_s=0.0,
    ))
    # First over-threshold tick doesn't fire (fire_after=2)
    assert eng.evaluate(_snap(1.0, cpu_pct=99)) == []
    transitions = eng.evaluate(_snap(2.0, cpu_pct=99))
    assert len(transitions) == 1
    assert transitions[0].new_state is AlertState.FIRING


def test_rule_resolves_after_clear_after_clean_ticks():
    eng = RuleEngine()
    eng.register(HealthRule(
        id="cpu", description="x", severity=Severity.WARNING,
        predicate=_gt("cpu_pct", 90.0), message_template="cpu high",
        metric="cpu_pct", threshold=90.0,
        fire_after=1, clear_after=2, cooldown_s=0.0,
    ))
    eng.evaluate(_snap(1.0, cpu_pct=99))   # fires immediately
    # One clean tick is not enough
    assert eng.evaluate(_snap(2.0, cpu_pct=10))[0:] == []
    transitions = eng.evaluate(_snap(3.0, cpu_pct=10))
    assert len(transitions) == 1
    assert transitions[0].new_state is AlertState.RESOLVED


def test_cooldown_blocks_immediate_refire():
    eng = RuleEngine()
    eng.register(HealthRule(
        id="cpu", description="x", severity=Severity.WARNING,
        predicate=_gt("cpu_pct", 90.0), message_template="cpu high",
        metric="cpu_pct", threshold=90.0,
        fire_after=1, clear_after=1, cooldown_s=10.0,
    ))
    eng.evaluate(_snap(1.0, cpu_pct=99))
    eng.evaluate(_snap(2.0, cpu_pct=10))   # resolves
    # Re-firing within cooldown should not produce a new transition.
    t = eng.evaluate(_snap(3.0, cpu_pct=99))
    assert t == []


def test_predicate_with_missing_field_does_not_fire():
    eng = RuleEngine()
    eng.register(HealthRule(
        id="cam", description="x", severity=Severity.WARNING,
        predicate=_gt("camera_latency_ms", 100.0), message_template="",
        metric="camera_latency_ms", threshold=100.0,
        fire_after=1, clear_after=1, cooldown_s=0.0,
    ))
    # camera_latency_ms is None (default) → predicate returns False.
    assert eng.evaluate(_snap(1.0)) == []


def test_duplicate_rule_id_rejected():
    eng = RuleEngine()
    r = HealthRule(id="x", description="", severity=Severity.INFO,
                    predicate=lambda s: False, message_template="")
    eng.register(r)
    with pytest.raises(ValueError, match="duplicate"):
        eng.register(r)


def test_unregister_removes_rule():
    eng = RuleEngine()
    eng.register(HealthRule(
        id="rm", description="", severity=Severity.INFO,
        predicate=lambda s: True, message_template=""))
    assert eng.unregister("rm") is True
    assert eng.evaluate(_snap()) == []


def test_default_rules_load_with_unique_ids():
    rules = default_rules()
    ids = [r.id for r in rules]
    assert len(ids) == len(set(ids))
    assert "camera_latency_warn" in ids
    assert "sensor_failures" in ids
    assert "stream_stalled" in ids


def test_message_template_interpolation_pulls_from_snapshot():
    eng = RuleEngine()
    eng.register(HealthRule(
        id="cam", description="", severity=Severity.WARNING,
        predicate=_gt("camera_latency_ms", 100.0),
        message_template="cam {camera_latency_ms:.0f}ms",
        metric="camera_latency_ms", threshold=100.0,
        fire_after=1, clear_after=1, cooldown_s=0.0,
    ))
    t = eng.evaluate(_snap(1.0, camera_latency_ms=150.0))
    assert t[0].message() == "cam 150ms"


def test_stream_stalled_predicate_handles_none():
    pred = _stream_stalled(2.0)
    assert pred(_snap()) is False
    assert pred(_snap(last_sample_age_s=5.0)) is True
    assert pred(_snap(last_sample_age_s=0.5)) is False
