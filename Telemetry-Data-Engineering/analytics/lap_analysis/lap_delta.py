"""Live lap-delta calculation (Stage 2 advanced feature).

The lap delta is the time difference, at the current track position, between
the current lap and a *reference* lap (typically the driver's personal best
or a team-supplied target).

    delta = t_now − t_ref(d_now)

      t_now       = seconds elapsed in the current lap so far
      d_now       = cumulative lap distance, metres
      t_ref(d)    = elapsed-time-at-distance function from the reference lap,
                    built by linear interpolation over the reference samples.

Sign convention: NEGATIVE = ahead of reference (faster), POSITIVE = behind
(slower). This matches the convention used on every race-engineering
dashboard from MoTeC to Pi Toolbox.

The class is stateful and incremental — feed it one sample at a time as
they come off the wire, and it tells you:
  - current delta (in seconds, vs the reference)
  - whether a new lap was completed on this sample
  - whether the just-completed lap is a new personal best

When no reference lap exists yet (first lap of a session), `delta` returns
None and the first complete lap is automatically promoted to be the
reference.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from backend.telemetry.schema import TelemetrySample


@dataclass
class ReferenceLap:
    """A frozen lap, indexed by cumulative distance.

    Stored as two parallel numpy arrays so np.interp can do the lookup in
    O(log n) time per sample. Distances must be monotonically increasing —
    if a sample comes in with distance <= the previous one, we drop it
    rather than corrupt the interpolation domain.
    """
    lap_number: int
    lap_time: float
    distances: np.ndarray     # shape (N,), metres, strictly increasing
    elapsed: np.ndarray       # shape (N,), seconds, strictly increasing

    def time_at_distance(self, d: float) -> float:
        """Linear-interpolate the reference elapsed time at distance `d`."""
        if d <= self.distances[0]:
            return float(self.elapsed[0])
        if d >= self.distances[-1]:
            return float(self.elapsed[-1])
        return float(np.interp(d, self.distances, self.elapsed))


@dataclass
class LapDeltaResult:
    """One delta-calculator output per incoming sample."""
    timestamp: float            # absolute timestamp from the sample
    lap: int
    distance: float
    lap_elapsed: float          # seconds since this lap started
    delta: Optional[float]      # vs reference, or None if no reference yet
    reference_lap: Optional[int]
    reference_lap_time: Optional[float]
    lap_completed: bool = False    # True on the sample that crossed S/F
    completed_lap_time: Optional[float] = None
    new_best: bool = False         # the lap we just completed is a new best


@dataclass
class LapDeltaCalculator:
    """Stateful incremental lap-delta calculator.

    Usage:
        calc = LapDeltaCalculator()
        for sample in stream:
            result = calc.update(sample)
            if result.delta is not None:
                print(f"Δ {result.delta:+.3f}s")
    """
    # The reference lap (best so far, or one set externally).
    reference: Optional[ReferenceLap] = None

    # Live buffer for the *current* lap so we can promote it to reference
    # if it turns out to be the new best.
    _cur_lap: int = 0
    _cur_lap_start_t: Optional[float] = None
    _cur_distances: list[float] = field(default_factory=list)
    _cur_elapsed: list[float] = field(default_factory=list)
    _last_distance: float = -1.0

    def set_reference(self, ref: ReferenceLap) -> None:
        """Externally seed the reference lap (e.g. from a CSV target lap)."""
        self.reference = ref

    def update(self, sample: TelemetrySample) -> LapDeltaResult:
        """Process one sample and return the live delta + lap-event flags."""
        lap_completed = False
        completed_lap_time: Optional[float] = None
        new_best = False

        # Detect "new lap" by lap-number change (the generator already
        # increments `lap` so we trust it).
        if self._cur_lap == 0:
            # First sample we've ever seen → start the first lap fresh.
            self._cur_lap = sample.lap or 1
            self._cur_lap_start_t = sample.timestamp
        elif sample.lap != self._cur_lap:
            # Lap rolled over. The buffered samples ARE the completed lap.
            if self._cur_elapsed:
                completed_lap_time = self._cur_elapsed[-1]
                # Promote to reference if it's the first complete lap, or
                # if it's faster than the current reference.
                if (self.reference is None
                        or completed_lap_time < self.reference.lap_time):
                    new_best = True
                    self._promote_buffer_to_reference(
                        lap_number=self._cur_lap,
                        lap_time=completed_lap_time,
                    )
                lap_completed = True
            # Reset live buffer for the new lap.
            self._cur_lap = sample.lap
            self._cur_lap_start_t = sample.timestamp
            self._cur_distances = []
            self._cur_elapsed = []
            self._last_distance = -1.0

        # Buffer the current sample (monotonic-distance only). Use `is None`
        # rather than `or` — `_cur_lap_start_t == 0.0` is a valid value on
        # the very first lap of a session and `0.0 or x` would short-circuit.
        start_t = self._cur_lap_start_t if self._cur_lap_start_t is not None else sample.timestamp
        lap_elapsed = sample.timestamp - start_t
        d = sample.distance
        if d > self._last_distance:
            self._cur_distances.append(d)
            self._cur_elapsed.append(lap_elapsed)
            self._last_distance = d

        # Compute the live delta, if we have a reference.
        delta: Optional[float] = None
        ref_lap = self.reference.lap_number if self.reference else None
        ref_lt  = self.reference.lap_time   if self.reference else None
        if self.reference is not None:
            delta = lap_elapsed - self.reference.time_at_distance(d)

        return LapDeltaResult(
            timestamp=sample.timestamp,
            lap=self._cur_lap,
            distance=d,
            lap_elapsed=lap_elapsed,
            delta=delta,
            reference_lap=ref_lap,
            reference_lap_time=ref_lt,
            lap_completed=lap_completed,
            completed_lap_time=completed_lap_time,
            new_best=new_best,
        )

    # ------------------------------------------------------------------
    def _promote_buffer_to_reference(self, lap_number: int,
                                     lap_time: float) -> None:
        """Freeze the live buffer into a new reference lap."""
        if len(self._cur_distances) < 2:
            return
        d = np.asarray(self._cur_distances, dtype=float)
        t = np.asarray(self._cur_elapsed, dtype=float)
        self.reference = ReferenceLap(
            lap_number=lap_number,
            lap_time=float(lap_time),
            distances=d,
            elapsed=t,
        )


# ---------- helpers for constructing reference laps from history ----------

def reference_from_samples(samples: list[TelemetrySample]) -> Optional[ReferenceLap]:
    """Build a ReferenceLap from a sequence of TelemetrySample objects
    that all belong to the same lap. Returns None if too few samples."""
    if not samples or len(samples) < 2:
        return None
    samples = sorted(samples, key=lambda s: s.timestamp)
    t0 = samples[0].timestamp
    ds: list[float] = []
    ts: list[float] = []
    last_d = -1.0
    for s in samples:
        if s.distance > last_d:
            ds.append(s.distance)
            ts.append(s.timestamp - t0)
            last_d = s.distance
    if len(ds) < 2:
        return None
    return ReferenceLap(
        lap_number=samples[0].lap or 1,
        lap_time=ts[-1],
        distances=np.asarray(ds, dtype=float),
        elapsed=np.asarray(ts, dtype=float),
    )
