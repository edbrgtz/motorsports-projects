"""Tests for the real-time integrator (Milestone 10)."""

import math
import numpy as np
import pytest

from physics import Vehicle
from realtime import (
    RealTimeCar, CarState, nearest_segment_distance, is_on_track,
)


def _car():
    return RealTimeCar(Vehicle())


# ---------- input clamping ----------

def test_inputs_clamp_outside_range():
    """Out-of-range inputs should saturate, not blow up the integrator."""
    car = _car()
    s = car.step(0.05, throttle=5.0, brake=-2.0, steering=10.0)  # all bogus
    assert math.isfinite(s.v)
    assert math.isfinite(s.x) and math.isfinite(s.y)


# ---------- longitudinal ----------

def test_car_at_rest_with_no_input_stays_near_rest():
    """No throttle, no brake at v=0 → drag ~0, accel ~0. Should stay slow."""
    car = _car()
    car.reset(v=0.0)
    for _ in range(20):
        car.step(0.02, throttle=0.0, brake=0.0, steering=0.0)
    assert car.state.v < 0.5  # well below 2 km/h


def test_throttle_accelerates_from_rest():
    car = _car()
    car.reset(v=0.0)
    for _ in range(100):  # 2 seconds
        car.step(0.02, throttle=1.0, brake=0.0, steering=0.0)
    assert car.state.v > 10.0   # at least 36 km/h after 2 s of full throttle


def test_brake_decelerates_moving_car():
    car = _car()
    car.reset(v=50.0, heading=0.0)
    for _ in range(50):  # 1 second of full brake
        car.step(0.02, throttle=0.0, brake=1.0, steering=0.0)
    assert car.state.v < 50.0
    # decel should be at least 0.5 g => 50 - 4.9 = 45 m/s max
    assert car.state.v < 45.0


def test_drag_slows_unpowered_car():
    car = _car()
    car.reset(v=80.0)
    v0 = 80.0
    for _ in range(100):  # 2 seconds coasting
        car.step(0.02, throttle=0.0, brake=0.0, steering=0.0)
    assert car.state.v < v0  # drag should bleed speed


# ---------- lateral / steering ----------

def test_steering_at_zero_speed_does_nothing():
    car = _car()
    car.reset(v=0.0)
    car.step(0.05, throttle=0.0, brake=0.0, steering=1.0)
    # Heading shouldn't change measurably (no speed → no lateral force possible)
    assert abs(car.state.heading) < 1e-6


def test_steering_at_speed_changes_heading():
    car = _car()
    car.reset(v=30.0, heading=0.0)
    h0 = car.state.heading
    for _ in range(20):
        car.step(0.05, throttle=0.5, brake=0.0, steering=1.0)
    assert car.state.heading != pytest.approx(h0)
    # Left steering should produce positive heading change
    assert car.state.heading > h0


# ---------- position integration ----------

def test_position_advances_in_heading_direction():
    car = _car()
    car.reset(x=0.0, y=0.0, heading=0.0, v=40.0)
    car.step(0.05, throttle=0.0, brake=0.0, steering=0.0)
    # Heading=0 means +x. Position should have moved in +x by ~v*dt
    assert car.state.x > 0
    assert abs(car.state.y) < 0.1
    assert car.state.x == pytest.approx(40.0 * 0.05, rel=0.05)


# ---------- track helpers ----------

def test_on_track_for_point_on_polyline():
    tx = np.array([0.0, 100.0, 200.0])
    ty = np.array([0.0, 0.0, 0.0])
    assert is_on_track(50.0, 0.0, tx, ty, track_width_m=12.0)
    assert is_on_track(50.0, 5.5, tx, ty, track_width_m=12.0)  # within 6m
    assert not is_on_track(50.0, 8.0, tx, ty, track_width_m=12.0)


def test_nearest_segment_distance_matches_perpendicular():
    tx = np.array([0.0, 100.0])
    ty = np.array([0.0, 0.0])
    d, _ = nearest_segment_distance(50.0, 3.0, tx, ty)
    assert d == pytest.approx(3.0, rel=1e-6)
