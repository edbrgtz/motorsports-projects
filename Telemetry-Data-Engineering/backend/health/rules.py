"""Health-rule engine (Stage 5C).

A `HealthRule` is a small predicate over a `HealthSnapshot`. The
engine evaluates every rule on every snapshot, applies **hysteresis**
(the predicate must hold for N consecutive ticks to fire and N
consecutive failures to resolve), tracks per-rule state, and yields
state-change events that the alert manager turns into alerts.

The default rule set covers exactly the metrics the brief calls out:

  - CPU load > 90 %                       warning
  - GPU temperature > 80 °C               warning
  - GPU temperature > 90 °C               critical
  - camera_latency_ms > 100 ms            warning
  - camera_latency_ms > 250 ms            critical
  - sensor_failures > 0                   critical
  - dropped_packets growing               warning
  - telemetry stream stalled > 2 s        critical
  - CAN decode-error rate > 1 %           warning

…plus a few platform-specific ones (memory, DB latency, fail-safe
state) so the dashboard has something to render even on a small
laptop test rig.

Custom rules are added through `register(rule)`. Same predicate
shape, same hysteresis story — no special-casing.
"""

from __future__ import annotations
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .schema import AlertState, HealthSnapshot, Severity

log = logging.getLogger(__name__)


# ---------- rule type ----------

Predicate = Callable[[HealthSnapshot], bool]


@dataclass
class HealthRule:
    """One rule. Predicate-on-snapshot + metadata."""
    id: str
    description: str
    severity: Severity
    predicate: Predicate
    message_template: str
    metric: Optional[str] = None      # the field the rule is about (for the UI)
    threshold: Optional[float] = None
    fire_after: int = 2               # consecutive evals to fire
    clear_after: int = 3              # consecutive clears to resolve
    cooldown_s: float = 10.0          # min seconds between re-firings


@dataclass
class _RuleState:
    consecutive_true: int = 0
    consecutive_false: int = 0
    is_firing: bool = False
    last_fired_at: float = 0.0


@dataclass
class RuleTransition:
    """A state change produced by one tick of the engine."""
    rule: HealthRule
    new_state: AlertState
    snapshot: HealthSnapshot
    fired_value: Optional[float] = None

    def message(self) -> str:
        # Build the human message. For FIRING transitions, interpolate
        # the offending metric from the snapshot ({cpu_pct}, …). For
        # RESOLVED, the metric has already cleared so the original
        # template would render misleading values like "0.0s ago" —
        # use a fixed "resolved" message instead.
        if self.new_state is AlertState.RESOLVED:
            return f"{self.rule.description} — resolved"
        try:
            return self.rule.message_template.format(**self.snapshot.as_dict())
        except (KeyError, ValueError):
            return self.rule.message_template


# ---------- engine ----------

class RuleEngine:
    """Registry + evaluator + hysteresis bookkeeping."""

    def __init__(self) -> None:
        self.rules: list[HealthRule] = []
        self._state: dict[str, _RuleState] = {}

    def register(self, rule: HealthRule) -> None:
        if any(r.id == rule.id for r in self.rules):
            raise ValueError(f"duplicate rule id: {rule.id}")
        self.rules.append(rule)
        self._state[rule.id] = _RuleState()

    def unregister(self, rule_id: str) -> bool:
        before = len(self.rules)
        self.rules = [r for r in self.rules if r.id != rule_id]
        self._state.pop(rule_id, None)
        return len(self.rules) != before

    def state_of(self, rule_id: str) -> Optional[_RuleState]:
        return self._state.get(rule_id)

    def evaluate(self, snap: HealthSnapshot) -> list[RuleTransition]:
        """Run every rule against `snap`. Return any state transitions."""
        out: list[RuleTransition] = []
        for rule in self.rules:
            st = self._state[rule.id]
            try:
                hit = bool(rule.predicate(snap))
            except Exception:                              # noqa: BLE001
                log.exception("rule %s predicate raised", rule.id)
                hit = False
            if hit:
                st.consecutive_true += 1
                st.consecutive_false = 0
            else:
                st.consecutive_false += 1
                st.consecutive_true = 0

            # FIRING transition
            if not st.is_firing and st.consecutive_true >= rule.fire_after:
                cooldown_ok = (
                    snap.timestamp - st.last_fired_at >= rule.cooldown_s
                )
                if cooldown_ok:
                    st.is_firing = True
                    st.last_fired_at = snap.timestamp
                    out.append(RuleTransition(
                        rule=rule, new_state=AlertState.FIRING,
                        snapshot=snap,
                        fired_value=_metric_value(snap, rule.metric),
                    ))

            # RESOLVED transition
            elif st.is_firing and st.consecutive_false >= rule.clear_after:
                st.is_firing = False
                out.append(RuleTransition(
                    rule=rule, new_state=AlertState.RESOLVED,
                    snapshot=snap,
                    fired_value=_metric_value(snap, rule.metric),
                ))
        return out

    def active_rules(self) -> list[HealthRule]:
        """Rules currently in FIRING state."""
        return [r for r in self.rules if self._state[r.id].is_firing]

    def describe(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for r in self.rules:
            st = self._state[r.id]
            out.append({
                "id": r.id,
                "description": r.description,
                "severity": r.severity.value,
                "metric": r.metric,
                "threshold": r.threshold,
                "fire_after": r.fire_after,
                "clear_after": r.clear_after,
                "cooldown_s": r.cooldown_s,
                "firing": st.is_firing,
                "consecutive_true": st.consecutive_true,
                "consecutive_false": st.consecutive_false,
                "last_fired_at": st.last_fired_at,
            })
        return out


# ---------- helpers ----------

def _metric_value(snap: HealthSnapshot, name: Optional[str]) -> Optional[float]:
    if name is None:
        return None
    v = getattr(snap, name, None)
    try:
        return None if v is None else float(v)
    except (TypeError, ValueError):
        return None


def _gt(name: str, threshold: float) -> Predicate:
    def _p(s: HealthSnapshot) -> bool:
        v = getattr(s, name, None)
        return v is not None and float(v) > threshold
    return _p


def _stream_stalled(threshold_s: float) -> Predicate:
    def _p(s: HealthSnapshot) -> bool:
        v = s.last_sample_age_s
        return v is not None and v > threshold_s
    return _p


def _decode_err_rate(threshold: float) -> Predicate:
    def _p(s: HealthSnapshot) -> bool:
        if s.can_frames_in is None or s.can_frames_in == 0:
            return False
        bad = (s.can_decode_errors or 0) + (s.can_unknown_id or 0)
        return (bad / s.can_frames_in) > threshold
    return _p


# ---------- default ruleset ----------

def default_rules() -> list[HealthRule]:
    """Returns a fresh list of the default rules (one per call)."""
    return [
        HealthRule(
            id="cpu_high",
            description="Process CPU usage above 90 %",
            severity=Severity.WARNING,
            metric="cpu_pct", threshold=90.0,
            predicate=_gt("cpu_pct", 90.0),
            message_template="CPU at {cpu_pct:.0f}% (>90%)",
        ),
        HealthRule(
            id="gpu_warm",
            description="GPU temperature above 80 °C",
            severity=Severity.WARNING,
            metric="gpu_temp_c", threshold=80.0,
            predicate=_gt("gpu_temp_c", 80.0),
            message_template="GPU {gpu_temp_c:.0f}°C (>80°C)",
        ),
        HealthRule(
            id="gpu_critical",
            description="GPU temperature above 90 °C",
            severity=Severity.CRITICAL,
            metric="gpu_temp_c", threshold=90.0,
            predicate=_gt("gpu_temp_c", 90.0),
            message_template="GPU CRITICAL {gpu_temp_c:.0f}°C — throttle now",
        ),
        HealthRule(
            id="camera_latency_warn",
            description="Camera latency above 100 ms",
            severity=Severity.WARNING,
            metric="camera_latency_ms", threshold=100.0,
            predicate=_gt("camera_latency_ms", 100.0),
            message_template="Camera latency {camera_latency_ms:.0f} ms (>100 ms)",
        ),
        HealthRule(
            id="camera_latency_critical",
            description="Camera latency above 250 ms — autonomy degraded",
            severity=Severity.CRITICAL,
            metric="camera_latency_ms", threshold=250.0,
            predicate=_gt("camera_latency_ms", 250.0),
            message_template="Camera latency {camera_latency_ms:.0f} ms — driverless cannot rely on perception",
        ),
        HealthRule(
            id="sensor_failures",
            description="One or more sensors reporting failures",
            severity=Severity.CRITICAL,
            metric="sensor_failures", threshold=0.0,
            predicate=_gt("sensor_failures", 0.0),
            message_template="{sensor_failures:.0f} sensor failure(s) reported",
        ),
        HealthRule(
            id="dropped_packets",
            description="Dropped packets accumulating",
            severity=Severity.WARNING,
            metric="dropped_packets", threshold=0.0,
            predicate=_gt("dropped_packets", 0.0),
            message_template="{dropped_packets:.0f} dropped packets observed",
        ),
        HealthRule(
            id="stream_stalled",
            description="Telemetry stream stalled (no sample for > 2 s)",
            severity=Severity.CRITICAL,
            metric="last_sample_age_s", threshold=2.0,
            predicate=_stream_stalled(2.0),
            fire_after=1,
            message_template="Stream stalled — last sample {last_sample_age_s:.1f}s ago",
        ),
        HealthRule(
            id="can_decode_error_rate",
            description="CAN decode error rate above 1 %",
            severity=Severity.WARNING,
            metric="can_decode_errors",
            predicate=_decode_err_rate(0.01),
            message_template="CAN decode error rate exceeds 1 %",
        ),
        HealthRule(
            id="memory_high",
            description="System memory above 95 %",
            severity=Severity.WARNING,
            metric="memory_pct", threshold=95.0,
            predicate=_gt("memory_pct", 95.0),
            message_template="Memory at {memory_pct:.0f}% (>95%)",
        ),
    ]
