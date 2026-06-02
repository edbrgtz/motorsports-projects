"""Tests for pipelines.processing.events."""

from __future__ import annotations

from backend.telemetry.schema import TelemetrySample
from pipelines.processing.events import detect_events
from tests.test_lap_summary import _lap


def _sample(t, **kw):
    base = dict(session_id="t", timestamp=t,
                speed=60.0, rpm=8000.0, gear=4,
                throttle=1.0, brake=0.0, distance=t * 60.0, lap=1)
    base.update(kw)
    return TelemetrySample(**base)


def test_lap_starts_emit_one_per_lap():
    samples = _lap(1, 80.0) + _lap(2, 80.0) + _lap(3, 80.0)
    events = detect_events(samples, session_id="t")
    starts = [e for e in events if e.kind == "lap_start"]
    assert {e.lap for e in starts} == {1, 2, 3}


def test_sector_crossings_three_per_lap():
    samples = _lap(1, 80.0) + _lap(2, 80.0)
    events = detect_events(samples, session_id="t", n_sectors=3)
    crossings_l1 = [e for e in events
                    if e.kind == "sector_crossing" and e.lap == 1]
    # In a triangular-speed lap, the third crossing might land exactly on
    # the final sample; allow 2 or 3.
    assert 2 <= len(crossings_l1) <= 3
    sectors = sorted(e.payload["sector"] for e in crossings_l1)
    assert sectors[0] == 1
    assert sectors[-1] in (2, 3)


def test_hard_brake_fires_on_quick_stab():
    # 5 release samples, then a rapid stab to 0.8 within ~50 ms.
    samples = [_sample(t=i * 0.05, brake=0.0) for i in range(5)]
    samples.append(_sample(t=0.30, brake=0.8))
    events = detect_events(samples, session_id="t")
    hb = [e for e in events if e.kind == "hard_brake"]
    assert len(hb) >= 1
    assert hb[0].payload["to"] >= 0.6


def test_no_hard_brake_for_gradual_pressure():
    samples = [
        _sample(t=0.0, brake=0.0),
        _sample(t=0.5, brake=0.2),
        _sample(t=1.0, brake=0.4),
        _sample(t=1.5, brake=0.6),     # slow ramp — not a stab
    ]
    events = detect_events(samples, session_id="t")
    assert not any(e.kind == "hard_brake" for e in events)


def test_pit_segment_round_trip():
    # high speed for a bit, then slow for >5s, then back to track pace
    samples = []
    t = 0.0
    for _ in range(20):
        samples.append(_sample(t=t, speed=70.0))     # 252 km/h
        t += 0.1
    for _ in range(80):                              # 8s at pit pace
        samples.append(_sample(t=t, speed=15.0))     # 54 km/h
        t += 0.1
    for _ in range(20):
        samples.append(_sample(t=t, speed=70.0))
        t += 0.1
    events = detect_events(samples, session_id="t")
    pits = [e for e in events if e.kind in ("pit_entry", "pit_exit")]
    assert {"pit_entry", "pit_exit"}.issubset({e.kind for e in pits})


def test_off_track_segment_after_seeing_real_pace():
    # short coast at low speed after we've been quick → off_track
    samples = []
    t = 0.0
    for _ in range(20):
        samples.append(_sample(t=t, speed=70.0))     # establish pace
        t += 0.1
    # ~2 seconds of coasting at 8 m/s (28 km/h)
    for _ in range(20):
        samples.append(_sample(
            t=t, speed=8.0, throttle=0.0, brake=0.0))
        t += 0.1
    samples.append(_sample(t=t, speed=70.0))         # back to pace
    events = detect_events(samples, session_id="t")
    assert any(e.kind == "off_track" for e in events)


def test_events_have_session_id_stamped():
    events = detect_events(_lap(1, 80.0) + _lap(2, 80.0),
                            session_id="my-session")
    assert events
    assert all(e.session_id == "my-session" for e in events)
