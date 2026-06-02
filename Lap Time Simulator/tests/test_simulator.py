"""End-to-end simulator tests on synthetic tracks with known answers."""

import math
import numpy as np
import pytest

from physics import Vehicle, G
from track import Track
from main import simulate


def _flat_track(length: float = 2000.0, ds: float = 1.0,
                curvature: np.ndarray | None = None) -> Track:
    d = np.arange(0.0, length + ds, ds)
    k = np.zeros_like(d) if curvature is None else curvature
    return Track(name="synthetic", distance=d, curvature=k)


def test_lap_time_on_pure_straight_is_finite():
    car = Vehicle()
    track = _flat_track(length=2000.0)
    sim = simulate(track, car)
    assert sim["lap_time"] > 0
    assert sim["speed"].mean() <= car.v_max + 1e-6


def test_terminal_speed_balances_drag_and_power():
    """At terminal speed, max_longitudinal_accel must cross zero — i.e. the
    wheel force exactly equals drag. Find it by bisection on the physics."""
    car = Vehicle(v_max=200.0)  # un-clamp

    lo, hi = 20.0, 200.0
    for _ in range(60):
        mid = 0.5 * (lo + hi)
        if car.max_longitudinal_accel(mid, 0.0) > 0:
            lo = mid
        else:
            hi = mid
    v_terminal = 0.5 * (lo + hi)

    # at terminal v, wheel force should equal drag within ~2%
    f_drag = car.drag(v_terminal)
    f_wheel = car.drivetrain.wheel_force(v_terminal, car.engine)
    assert f_wheel == pytest.approx(f_drag, rel=0.02)


def test_constant_radius_corner_matches_formula():
    """On a constant-radius loop (no straights for accel/brake transitions),
    sim speed should converge to the cornering-limit formula."""
    R = 60.0
    length = 400.0
    ds = 0.5
    d = np.arange(0.0, length + ds, ds)
    k = np.full_like(d, 1.0 / R)
    track = Track(name="circle", distance=d, curvature=k)

    # No-downforce, no-load-sens vehicle so v = sqrt(mu * g * R) is exact
    car = Vehicle(cl_a=0.0, load_sens_exp=0.0, v_max=200.0)
    speed = simulate(track, car)["speed"]

    expected = math.sqrt(car.mu0 * G * R)
    # mid-corner speed should hit the limit
    mid = len(speed) // 2
    assert speed[mid] == pytest.approx(expected, rel=2e-2)


def test_lap_time_scales_inversely_with_track_speed():
    """If everything is constant, doubling track length should ~double lap time."""
    car = Vehicle()
    t1 = simulate(_flat_track(length=2000), car)["lap_time"]
    t2 = simulate(_flat_track(length=4000), car)["lap_time"]
    assert t2 / t1 == pytest.approx(2.0, rel=0.10)


def test_more_grip_means_faster_lap():
    """Monotonicity: raising mu0 should never make the lap slower."""
    track_csv = np.array([
        [0, 0], [200, 0], [260, 0.02], [320, 0.02], [380, 0], [600, 0],
    ])
    d = np.arange(0, track_csv[-1, 0] + 1, 1.0)
    k = np.interp(d, track_csv[:, 0], np.abs(track_csv[:, 1]))
    track = Track(name="x", distance=d, curvature=k)

    t_low = simulate(track, Vehicle(mu0=1.20))["lap_time"]
    t_high = simulate(track, Vehicle(mu0=1.80))["lap_time"]
    assert t_high < t_low
