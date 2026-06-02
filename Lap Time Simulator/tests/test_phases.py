"""Tests for the phase classifier (Milestone 2)."""

import numpy as np
import pytest

from physics import Vehicle
from track import Track
from main import (
    simulate,
    PHASE_ACCEL, PHASE_BRAKE, PHASE_CORNER, PHASE_TOPSPEED,
)


def _track(distance: np.ndarray, curvature: np.ndarray, name: str = "synth") -> Track:
    return Track(name=name, distance=distance, curvature=curvature)


def _straight_corner_straight(corner_kappa: float = 0.04,
                              corner_len: float = 80.0,
                              straight_len: float = 600.0,
                              ds: float = 1.0) -> Track:
    """Long straight → tight corner → long straight. Forces brake-then-accel."""
    total = 2 * straight_len + corner_len
    d = np.arange(0.0, total + ds, ds)
    k = np.zeros_like(d)
    a = int(straight_len / ds)
    b = a + int(corner_len / ds)
    k[a:b] = corner_kappa
    return _track(d, k)


def test_braking_before_corner_exists():
    car = Vehicle()
    track = _straight_corner_straight(corner_kappa=0.04)
    phase = simulate(track, car)["phase"]

    # there must be at least some BRAKE-coded samples ahead of the corner
    corner_start = int(np.argmax(track.curvature > 0))
    pre_corner = phase[:corner_start]
    assert np.any(pre_corner == PHASE_BRAKE), \
        "no braking detected ahead of the corner"


def test_cornering_phase_inside_corner():
    car = Vehicle()
    track = _straight_corner_straight(corner_kappa=0.04, corner_len=120.0)
    phase = simulate(track, car)["phase"]

    corner_mask = track.curvature > 0.03
    inside = phase[corner_mask]
    # at least half of the in-corner samples should be cornering-limited
    assert (inside == PHASE_CORNER).mean() > 0.5


def test_acceleration_after_corner_exists():
    car = Vehicle()
    track = _straight_corner_straight(corner_kappa=0.04)
    phase = simulate(track, car)["phase"]

    corner_end = int(np.argmax(track.curvature > 0)) \
                 + int(np.sum(track.curvature > 0))
    post_corner = phase[corner_end:]
    assert np.any(post_corner == PHASE_ACCEL), \
        "no acceleration phase detected after the corner"


def test_topspeed_phase_on_long_straight():
    """With a generous v_max clamp and a very long straight, eventually the
    car should hit and stay at the clamp."""
    car = Vehicle(v_max=70.0)  # easy to reach
    d = np.arange(0.0, 4000.0, 1.0)
    k = np.zeros_like(d)
    track = _track(d, k)
    phase = simulate(track, car)["phase"]

    assert np.any(phase == PHASE_TOPSPEED)


def test_phases_cover_every_sample():
    """Phase array must classify every meter — no -1s or unset values."""
    car = Vehicle()
    track = _straight_corner_straight()
    phase = simulate(track, car)["phase"]
    valid = {PHASE_ACCEL, PHASE_BRAKE, PHASE_CORNER, PHASE_TOPSPEED}
    assert set(np.unique(phase)).issubset(valid)
    assert len(phase) == len(track.distance)


def test_brake_zone_precedes_corner_in_distance():
    """The brake phase should physically come before the cornering phase,
    not be sprinkled randomly."""
    car = Vehicle()
    track = _straight_corner_straight(corner_kappa=0.05, corner_len=100.0,
                                      straight_len=800.0)
    phase = simulate(track, car)["phase"]

    brake_idxs = np.where(phase == PHASE_BRAKE)[0]
    corner_idxs = np.where(phase == PHASE_CORNER)[0]
    assert len(brake_idxs) > 0 and len(corner_idxs) > 0
    # last brake sample should be at or before first cornering sample
    assert brake_idxs[-1] <= corner_idxs[0] + 5  # 5 m grace for boundary
