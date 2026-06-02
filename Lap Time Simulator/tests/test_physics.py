"""Unit tests for physics primitives.

Strategy: test each formula against a hand-calculable case rather than against
the implementation. If the formula's wrong, the test fails for the right
reason.
"""

import math
import pytest

from physics import Vehicle, Engine, Drivetrain, G, RHO_AIR


# ---------- aero ----------

def test_drag_quadratic_in_speed():
    car = Vehicle()
    # F_d = 0.5 * rho * Cd*A * v^2  -> doubling v should quadruple drag
    assert car.drag(40.0) == pytest.approx(4 * car.drag(20.0), rel=1e-9)


def test_drag_matches_formula():
    car = Vehicle(cd_a=1.0)
    v = 30.0
    expected = 0.5 * RHO_AIR * 1.0 * v * v
    assert car.drag(v) == pytest.approx(expected, rel=1e-9)


def test_downforce_increases_grip():
    car = Vehicle()
    a_low = car.a_grip(10.0)
    a_high = car.a_grip(80.0)
    assert a_high > a_low, "downforce should raise grip-limited accel at higher speed"


# ---------- cornering ----------

def test_straight_returns_v_max():
    car = Vehicle(v_max=90.0)
    assert car.max_cornering_speed(0.0) == pytest.approx(90.0)


def test_tighter_corner_is_slower():
    car = Vehicle()
    v_fast = car.max_cornering_speed(0.005)   # R = 200 m
    v_slow = car.max_cornering_speed(0.05)    # R =  20 m
    assert v_fast > v_slow > 0


def test_cornering_speed_obeys_force_balance():
    """No-downforce limit: v = sqrt(mu * g * R). Disable Cl_a and load
    sensitivity to make this exact, then check the closed-form answer."""
    car = Vehicle(cl_a=0.0, load_sens_exp=0.0, v_max=200.0)
    R = 50.0
    v = car.max_cornering_speed(1.0 / R)
    expected = math.sqrt(car.mu0 * G * R)
    assert v == pytest.approx(expected, rel=5e-3)


# ---------- friction ellipse ----------

def test_no_long_grip_when_at_lateral_limit():
    car = Vehicle()
    R = 30.0
    v_corner = car.max_cornering_speed(1.0 / R)
    # at the cornering limit there should be no room for accel or brake
    assert car.max_longitudinal_accel(v_corner, 1.0 / R) == pytest.approx(0.0, abs=0.05)
    assert car.max_longitudinal_decel(v_corner, 1.0 / R) == pytest.approx(0.0, abs=0.05)


def test_full_brake_available_on_straight():
    car = Vehicle()
    d = car.max_longitudinal_decel(50.0, curvature=0.0)
    # should be a healthy multi-g brake when straight-line
    assert d > 1.5 * G


# ---------- engine + drivetrain ----------

def test_engine_clamps_at_redline_and_idle():
    e = Engine()
    assert e.power_at(e.rpm_redline + 5000) == pytest.approx(e.power_at(e.rpm_redline))
    assert e.power_at(0) == pytest.approx(e.power_at(e.rpm_idle))


def test_drivetrain_wheel_force_positive_in_range():
    e = Engine()
    dt = Drivetrain()
    # at a sensible road speed there must be at least one gear in its valid band
    assert dt.wheel_force(30.0, e) > 0


def test_drivetrain_uses_clutch_slip_below_idle():
    """At very low speed when the wheel-coupled RPM would be below idle,
    the clutch slips and the engine sits at idle. Wheel force should be
    positive (car can accelerate from rest like a real car)."""
    e = Engine(rpm_idle=8000, rpm_redline=15000)
    dt = Drivetrain(gear_ratios=[0.5], final_drive=1.0, tire_radius_m=0.5)
    f, gear, rpm = dt.select_gear(0.1, e)
    assert f > 0
    assert rpm == pytest.approx(e.rpm_idle)
    assert gear == 1
