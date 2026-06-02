"""Anomaly detection (Stage 3).

Two complementary checks:

  1. **Hard bounds** — values that physics says are impossible
     (negative speed, RPM > redline + safety margin, throttle outside
     [0,1], SoC outside [0,1], etc.). These are firing-line wrongs that
     point at a broken sensor or a corrupted packet on the wire.

  2. **Rolling z-score spike detection** — for soft, contextual anomalies
     like "RPM jumped from 8500 to 14000 in one sample" or "tire temp
     dropped 40°C between two consecutive packets". For each numeric
     channel we maintain a rolling window of the last `window` values
     and flag any sample whose deviation from the local mean exceeds
     `z_threshold` standard deviations.

Two entry points:

  - `analyze_anomalies(samples)`  → batch run over a whole session.
  - `AnomalyDetector`             → stateful, one-sample-at-a-time for
                                    the live broadcaster (`/ws/anomalies`).

Output is a list of `Anomaly` records: channel, type, value, expected
range / z-score, a one-line human explanation. The dashboard renders
those directly.
"""

from __future__ import annotations
from collections import deque
from dataclasses import dataclass, field
from typing import Iterable, Optional

import math

from backend.telemetry.schema import TelemetrySample


# ---------- physical bounds ----------
# Conservative envelopes — values *outside* these are almost certainly
# bad data, not a fast car. RPM ceiling is set above F1 max (~15k) to
# avoid false alarms on a kart-spec setup.
BOUNDS: dict[str, tuple[float, float]] = {
    "speed":        (0.0, 130.0),       # m/s  (≈ 468 km/h)
    "rpm":          (0.0, 20000.0),
    "gear":         (-1.0, 9.0),
    "throttle":     (0.0, 1.0),
    "brake":        (0.0, 1.0),
    "battery_soc":  (0.0, 1.0),
    "battery_temp": (-40.0, 200.0),
    "tire_temp_fl": (-20.0, 250.0),
    "tire_temp_fr": (-20.0, 250.0),
    "tire_temp_rl": (-20.0, 250.0),
    "tire_temp_rr": (-20.0, 250.0),
    "lat_g":        (-8.0, 8.0),
    "long_g":       (-8.0, 8.0),
}

# Channels we run the rolling z-score on. We *don't* z-score gear (steps)
# or throttle/brake (intentional driver action — spikes are valid).
Z_CHANNELS: tuple[str, ...] = (
    "speed", "rpm",
    "tire_temp_fl", "tire_temp_fr", "tire_temp_rl", "tire_temp_rr",
    "battery_temp",
)


@dataclass
class Anomaly:
    timestamp: float
    lap: int
    channel: str
    kind: str                  # "out_of_bounds" | "spike"
    value: float
    expected_min: Optional[float] = None
    expected_max: Optional[float] = None
    z_score: Optional[float] = None
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "timestamp": self.timestamp, "lap": self.lap,
            "channel": self.channel, "kind": self.kind,
            "value": self.value,
            "expected_min": self.expected_min, "expected_max": self.expected_max,
            "z_score": self.z_score, "reason": self.reason,
        }


# ---------- rolling statistics ----------

@dataclass
class _RollingStats:
    """Numerically-stable running mean + variance over a fixed-size window."""
    window: int
    _buf: deque = field(default_factory=deque)

    def push(self, x: float) -> tuple[float, float]:
        """Add x, return (mean, std) over the buffer *before* including x."""
        n = len(self._buf)
        if n == 0:
            mean = 0.0
            std = 0.0
        else:
            mean = sum(self._buf) / n
            var = sum((v - mean) ** 2 for v in self._buf) / n
            std = math.sqrt(var)
        self._buf.append(x)
        if len(self._buf) > self.window:
            self._buf.popleft()
        return mean, std


# ---------- live, stateful detector ----------

class AnomalyDetector:
    """Stateful — feed it one sample at a time, get a list of anomalies
    detected on THAT sample. Designed to live next to the broadcaster.

    Parameters:
      window       rolling window size (samples)
      z_threshold  spike if |x − μ| > z · σ  (and σ > eps)
      min_for_z    don't fire spikes until the buffer has this many points
    """

    def __init__(self, *, window: int = 20, z_threshold: float = 6.0,
                 min_for_z: int = 8):
        self.window = window
        self.z_threshold = z_threshold
        self.min_for_z = min_for_z
        self._stats: dict[str, _RollingStats] = {
            ch: _RollingStats(window=window) for ch in Z_CHANNELS
        }

    def check(self, s: TelemetrySample) -> list[Anomaly]:
        out: list[Anomaly] = []

        # 1) hard bounds
        for ch, (lo, hi) in BOUNDS.items():
            v = getattr(s, ch, None)
            if v is None:
                continue
            if v < lo or v > hi:
                out.append(Anomaly(
                    timestamp=s.timestamp, lap=s.lap, channel=ch,
                    kind="out_of_bounds", value=float(v),
                    expected_min=lo, expected_max=hi,
                    reason=f"{ch}={v:.2f} outside physical bounds [{lo}, {hi}]",
                ))

        # 2) rolling z-score spikes
        for ch, stats in self._stats.items():
            v = getattr(s, ch, None)
            if v is None:
                continue
            n_before = len(stats._buf)
            mean, std = stats.push(float(v))
            if n_before < self.min_for_z or std < 1e-6:
                continue
            z = (v - mean) / std
            if abs(z) >= self.z_threshold:
                out.append(Anomaly(
                    timestamp=s.timestamp, lap=s.lap, channel=ch,
                    kind="spike", value=float(v),
                    z_score=float(z),
                    reason=(f"{ch} jumped to {v:.1f} "
                            f"(local μ={mean:.1f}, σ={std:.2f}, |z|={abs(z):.1f})"),
                ))
        return out

    def reset(self) -> None:
        for s in self._stats.values():
            s._buf.clear()


# ---------- batch entry point ----------

def analyze_anomalies(samples: Iterable[TelemetrySample],
                      *, window: int = 20, z_threshold: float = 6.0,
                      min_for_z: int = 8) -> list[Anomaly]:
    """Batch detector — runs the live detector over a finite sequence."""
    det = AnomalyDetector(window=window, z_threshold=z_threshold,
                          min_for_z=min_for_z)
    out: list[Anomaly] = []
    for s in samples:
        out.extend(det.check(s))
    return out
