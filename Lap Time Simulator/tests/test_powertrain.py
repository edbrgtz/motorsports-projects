"""Tests for the powertrain model (Milestone 3)."""

import numpy as np
import pytest

from physics import Vehicle, Engine, Drivetrain
from track import Track
from main import simulate, PHASE_BRAKE


def _straight(length: float = 3000.0, ds: float = 1.0) -> Track:
    d = np.arange(0.0, length + ds, ds)
    return Track(name="s", distance=d, curvature=np.zeros_like(d))


# ---------- select_gear ----------

def test_select_gear_uses_clutch_slip_at_very_low_speed():
    """At v→0, the wheel-coupled RPM is below idle for every gear; the
    clutch slips and the engine sits at idle. Wheel force is positive so
    the car can launch from rest."""
    e = Engine(rpm_idle=8000, rpm_redline=15000)
    dt = Drivetrain(gear_ratios=[0.5], final_drive=1.0, tire_radius_m=0.5)
    force, gear, rpm = dt.select_gear(0.1, e)
    assert force > 0
    assert gear == 1
    assert rpm == pytest.approx(e.rpm_idle)


def test_select_gear_returns_zero_above_redline_in_top_gear_only():
    """If only top gear is over redline, the next-down gear must be picked."""
    e = Engine()
    dt = Drivetrain()
    force, gear, rpm = dt.select_gear(60.0, e)
    assert gear > 0
    assert rpm <= e.rpm_redline


def test_select_gear_uses_higher_gear_at_higher_speed():
    e = Engine()
    dt = Drivetrain()
    _, g_low, _ = dt.select_gear(20.0, e)
    _, g_high, _ = dt.select_gear(70.0, e)
    assert g_high >= g_low


def test_wheel_force_formula_matches_T_G_over_r():
    """Spot-check the F = T*G/r formula by computing it directly for a known
    gear at a known speed."""
    e = Engine()
    dt = Drivetrain()
    v = 30.0
    force, gear, rpm = dt.select_gear(v, e)
    gr = dt.gear_ratios[gear - 1]
    expected = (e.torque_at(rpm) * gr * dt.final_drive * dt.efficiency
                / dt.tire_radius_m)
    assert force == pytest.approx(expected, rel=1e-6)


# ---------- simulator-level checks ----------

def test_simulator_records_powertrain_traces():
    car = Vehicle()
    track = _straight()
    sim = simulate(track, car)
    n = len(track.distance)
    assert sim["rpm"].shape == (n,)
    assert sim["gear"].shape == (n,)
    assert sim["throttle"].shape == (n,)


def test_rpm_never_exceeds_redline():
    car = Vehicle()
    track = _straight(length=5000.0)
    sim = simulate(track, car)
    # Allow small numerical slop
    assert sim["rpm"].max() <= car.engine.rpm_redline + 5


def test_upshifts_when_accelerating_out_of_a_corner():
    """Starting from a low corner speed and accelerating onto a long straight,
    the gear sequence must contain at least one upshift."""
    car = Vehicle()
    d = np.arange(0.0, 4000.0, 1.0)
    k = np.zeros_like(d)
    k[50:150] = 0.04  # tight corner forces low speed early
    track = Track(name="cs", distance=d, curvature=k)
    sim = simulate(track, car)
    # measure shifts on the straight portion after the corner
    post = sim["gear"][200:]
    upshifts = int(np.sum(np.diff(post) > 0))
    assert upshifts >= 1, f"expected an upshift on the straight, got 0"


def test_throttle_zero_during_braking():
    """Anywhere the phase classifier says we're braking, throttle must be 0."""
    car = Vehicle()
    # straight → tight corner → straight forces a brake zone
    d = np.arange(0.0, 1500.0, 1.0)
    k = np.zeros_like(d)
    k[800:880] = 0.04
    track = Track(name="bc", distance=d, curvature=k)
    sim = simulate(track, car)
    brake_mask = sim["phase"] == PHASE_BRAKE
    if brake_mask.any():
        assert (sim["throttle"][brake_mask] == 0.0).all()


def test_throttle_in_valid_range():
    car = Vehicle()
    sim = simulate(_straight(), car)
    assert (sim["throttle"] >= 0).all()
    assert (sim["throttle"] <= 1.001).all()
