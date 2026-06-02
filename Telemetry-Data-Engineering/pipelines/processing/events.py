"""Event detection (Stage 4).

Discrete events extracted from continuous samples. The dashboard renders
these as race-engineer annotations (pit stops, off-tracks, big brake
applications, …) and Grafana panels overlay them as event markers.

Detected kinds:

  - `lap_start`        — first sample of each lap
  - `sector_crossing`  — crossing a sector boundary (3 per lap by default)
  - `hard_brake`       — brake pressure goes from ≤ 0.1 to ≥ 0.6 in
                         under ~80 ms (matches a stab-brake threshold
                         engineers actually use)
  - `pit_entry` /
    `pit_exit`         — long sustained low-speed segment (< 80 km/h
                         for ≥ 5 s on a track that otherwise sees > 200)
  - `off_track`        — sustained zero throttle + zero brake + slow speed
                         on what was previously a high-grip section
                         (heuristic; reliable enough for a flag)

The implementation is pure-Python (no Pandas dependency for events —
they're sparse) so it stays fast on multi-megasample sessions.
"""

from __future__ import annotations
from typing import Iterable

from backend.database.repository import SessionEvent
from backend.database.repository import TelemetryRepository
from backend.telemetry.schema import TelemetrySample


# ---------- tuning constants (intentionally constants, not magic) ----------
HARD_BRAKE_FROM = 0.10        # was at-most this
HARD_BRAKE_TO   = 0.60        # now at-least this
HARD_BRAKE_DT   = 0.10        # within this many seconds

PIT_SPEED_KMH       = 80.0
PIT_MIN_DURATION_S  = 5.0
TRACK_FAST_KMH      = 180.0   # only enter "pit" mode after seeing this

OFF_TRACK_SPEED_KMH = 40.0
OFF_TRACK_MIN_S     = 1.5


def detect_events(samples: Iterable[TelemetrySample],
                  *, session_id: str = "",
                  n_sectors: int = 3,
                  track_length_m: float | None = None,
                  ) -> list[SessionEvent]:
    """Run all detectors over `samples`. Order: chronological."""
    samples = sorted(samples, key=lambda s: s.timestamp)
    events: list[SessionEvent] = []
    events.extend(_lap_starts_and_sectors(
        samples, n_sectors=n_sectors, track_length_m=track_length_m,
    ))
    events.extend(_hard_brakes(samples))
    events.extend(_pit_segments(samples))
    events.extend(_off_track_segments(samples))
    events.sort(key=lambda e: e.timestamp)
    # Stamp the session id consistently.
    if session_id:
        for e in events:
            e.session_id = session_id
    return events


# ---------- detectors ----------

def _lap_starts_and_sectors(samples: list[TelemetrySample],
                             *, n_sectors: int,
                             track_length_m: float | None,
                             ) -> list[SessionEvent]:
    out: list[SessionEvent] = []
    if not samples:
        return out
    # lap_start = first sample of each lap (lap number transitions)
    prev_lap = None
    per_lap_start: dict[int, TelemetrySample] = {}
    for s in samples:
        if s.lap != prev_lap and s.lap > 0:
            out.append(SessionEvent(
                session_id=s.session_id, timestamp=s.timestamp,
                lap=s.lap, kind="lap_start",
                payload={"distance": s.distance},
            ))
            per_lap_start[s.lap] = s
            prev_lap = s.lap

    # Sector crossings inside each lap.
    if track_length_m is None:
        by_lap: dict[int, list[TelemetrySample]] = {}
        for s in samples:
            by_lap.setdefault(s.lap, []).append(s)
        if by_lap:
            track_length_m = max(
                (g[-1].distance - g[0].distance) for g in by_lap.values()
            )
    if track_length_m and track_length_m > 0 and n_sectors > 0:
        sec_size = track_length_m / n_sectors
        by_lap = {}
        for s in samples:
            by_lap.setdefault(s.lap, []).append(s)
        for lap_num, lap_samples in by_lap.items():
            if lap_num <= 0:
                continue
            d0 = lap_samples[0].distance
            cur_sector = 1
            for s in lap_samples:
                if cur_sector > n_sectors:
                    break
                if s.distance - d0 >= cur_sector * sec_size:
                    out.append(SessionEvent(
                        session_id=s.session_id, timestamp=s.timestamp,
                        lap=lap_num, kind="sector_crossing",
                        payload={"sector": cur_sector,
                                 "distance": s.distance},
                    ))
                    cur_sector += 1
    return out


def _hard_brakes(samples: list[TelemetrySample]) -> list[SessionEvent]:
    out: list[SessionEvent] = []
    state = "release"     # release | pressing
    armed_t: float | None = None
    armed_brake = 0.0
    for s in samples:
        if state == "release":
            if s.brake <= HARD_BRAKE_FROM:
                armed_t = s.timestamp
                armed_brake = s.brake
                state = "release"
            elif s.brake >= HARD_BRAKE_TO and armed_t is not None:
                dt = s.timestamp - armed_t
                if dt <= HARD_BRAKE_DT:
                    out.append(SessionEvent(
                        session_id=s.session_id, timestamp=s.timestamp,
                        lap=s.lap, kind="hard_brake",
                        payload={"from": armed_brake, "to": s.brake,
                                 "delta_t": dt,
                                 "speed_kmh": s.speed * 3.6},
                    ))
                state = "pressing"
        elif state == "pressing":
            if s.brake <= HARD_BRAKE_FROM:
                state = "release"
                armed_t = s.timestamp
                armed_brake = s.brake
    return out


def _pit_segments(samples: list[TelemetrySample]) -> list[SessionEvent]:
    out: list[SessionEvent] = []
    # Only consider a "pit" plausible after we've seen real track speed.
    seen_fast = False
    in_pit = False
    pit_t0: float | None = None
    pit_entry_sample: TelemetrySample | None = None
    last_slow_sample: TelemetrySample | None = None

    for s in samples:
        v_kmh = s.speed * 3.6
        if v_kmh >= TRACK_FAST_KMH:
            seen_fast = True
        if not seen_fast:
            continue
        if v_kmh < PIT_SPEED_KMH:
            if not in_pit:
                in_pit = True
                pit_t0 = s.timestamp
                pit_entry_sample = s
            last_slow_sample = s
        else:
            if in_pit and pit_entry_sample is not None and last_slow_sample is not None:
                duration = last_slow_sample.timestamp - (pit_t0 or last_slow_sample.timestamp)
                if duration >= PIT_MIN_DURATION_S:
                    out.append(SessionEvent(
                        session_id=pit_entry_sample.session_id,
                        timestamp=pit_entry_sample.timestamp,
                        lap=pit_entry_sample.lap, kind="pit_entry",
                        payload={"speed_kmh": pit_entry_sample.speed * 3.6,
                                 "duration_s": duration},
                    ))
                    out.append(SessionEvent(
                        session_id=s.session_id,
                        timestamp=s.timestamp,
                        lap=s.lap, kind="pit_exit",
                        payload={"speed_kmh": v_kmh},
                    ))
                in_pit = False
                pit_t0 = None
                pit_entry_sample = None
                last_slow_sample = None
    return out


def _off_track_segments(samples: list[TelemetrySample]) -> list[SessionEvent]:
    """Heuristic: short period of low speed with throttle and brake both off
    after we've seen real pace on this lap (suggests a spin or run-off)."""
    out: list[SessionEvent] = []
    in_off = False
    off_t0: float | None = None
    off_entry: TelemetrySample | None = None
    fast_seen_in_lap: set[int] = set()

    for s in samples:
        v_kmh = s.speed * 3.6
        if v_kmh >= TRACK_FAST_KMH:
            fast_seen_in_lap.add(s.lap)

        coast = s.throttle <= 0.02 and s.brake <= 0.02
        if coast and v_kmh < OFF_TRACK_SPEED_KMH and s.lap in fast_seen_in_lap:
            if not in_off:
                in_off = True
                off_t0 = s.timestamp
                off_entry = s
        else:
            if in_off and off_entry is not None and off_t0 is not None:
                duration = s.timestamp - off_t0
                if duration >= OFF_TRACK_MIN_S:
                    out.append(SessionEvent(
                        session_id=off_entry.session_id,
                        timestamp=off_entry.timestamp,
                        lap=off_entry.lap, kind="off_track",
                        payload={"duration_s": duration,
                                 "min_speed_kmh": v_kmh},
                    ))
                in_off = False
                off_t0 = None
                off_entry = None
    return out


# ---------- persistence ----------

def persist_events(repo: TelemetryRepository,
                   events: Iterable[SessionEvent]) -> int:
    return repo.insert_events(events)
