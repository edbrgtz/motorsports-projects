"""Tests for chassis weight transfer (Milestone 6)."""

import pytest
from physics import Vehicle, G


# ---------- conservation ----------

def test_no_accel_no_transfer():
    """At rest with no accel, all 4 tires must carry equal load (50:50 default)."""
    car = Vehicle(weight_dist_front=0.50, aero_balance_front=0.50)
    fl, fr, rl, rr = car.wheel_loads(0.0, a_long=0.0, a_lat=0.0)
    assert fl == pytest.approx(fr)
    assert rl == pytest.approx(rr)
    assert fl == pytest.approx(rl)


def test_total_load_conserved_under_modest_transfer():
    """Within the operating envelope (no inside-tire lift), total load is
    conserved exactly. At extreme inputs a tire can lift off (load=0) and
    conservation breaks — that's a real physical limit, not a bug."""
    car = Vehicle()
    v = 30.0
    for a_l in (-4.0, -2.0, 0.0, 2.0, 4.0):
        for a_y in (0.0, 3.0, 6.0):
            fl, fr, rl, rr = car.wheel_loads(v, a_long=a_l, a_lat=a_y)
            total = fl + fr + rl + rr
            expected = car.mass * G + car.downforce(v)
            assert total == pytest.approx(expected, rel=1e-6)


# ---------- direction of transfer ----------

def test_braking_transfers_load_to_front():
    car = Vehicle(weight_dist_front=0.50)
    fl_s, fr_s, rl_s, rr_s = car.wheel_loads(20.0, a_long=0.0, a_lat=0.0)
    fl_b, fr_b, rl_b, rr_b = car.wheel_loads(20.0, a_long=-10.0, a_lat=0.0)
    front_static = fl_s + fr_s
    front_brake  = fl_b + fr_b
    rear_static  = rl_s + rr_s
    rear_brake   = rl_b + rr_b
    assert front_brake > front_static
    assert rear_brake  < rear_static


def test_accel_transfers_load_to_rear():
    car = Vehicle(weight_dist_front=0.50)
    fl_s, fr_s, rl_s, rr_s = car.wheel_loads(20.0, a_long=0.0, a_lat=0.0)
    fl_a, fr_a, rl_a, rr_a = car.wheel_loads(20.0, a_long=+8.0, a_lat=0.0)
    assert (fl_a + fr_a) < (fl_s + fr_s)
    assert (rl_a + rr_a) > (rl_s + rr_s)


def test_lateral_transfer_to_outside():
    """Under our convention (left turn), R is outside — should gain load."""
    car = Vehicle()
    fl, fr, rl, rr = car.wheel_loads(20.0, a_long=0.0, a_lat=12.0)
    assert fr > fl
    assert rr > rl


# ---------- formulas ----------

def test_longitudinal_transfer_formula():
    """ΔW = m·a·h / L per axle should match exactly."""
    car = Vehicle(mass=1000, cg_height=0.40, wheelbase=2.50,
                  weight_dist_front=0.50, aero_balance_front=0.50,
                  cl_a=0.0)  # disable downforce for the unit-check
    a = 5.0
    fl, fr, rl, rr = car.wheel_loads(0.0, a_long=a, a_lat=0.0)
    expected_dW = 1000 * a * 0.40 / 2.50  # = 800 N transferred front -> rear
    front_total_static = car.mass * G * 0.50          # 4905 N
    rear_total_static  = car.mass * G * 0.50          # 4905 N
    assert (fl + fr) == pytest.approx(front_total_static - expected_dW, rel=1e-6)
    assert (rl + rr) == pytest.approx(rear_total_static  + expected_dW, rel=1e-6)


def test_higher_cg_means_more_transfer():
    """Raise CG with everything else fixed → larger transfer."""
    low  = Vehicle(cg_height=0.20)
    high = Vehicle(cg_height=0.50)
    fl_l, fr_l, rl_l, rr_l = low.wheel_loads(20.0, a_long=-8.0, a_lat=0.0)
    fl_h, fr_h, rl_h, rr_h = high.wheel_loads(20.0, a_long=-8.0, a_lat=0.0)
    front_low  = fl_l + fr_l
    front_high = fl_h + fr_h
    assert front_high > front_low


# ---------- coupling into grip ----------

def test_weight_transfer_reduces_total_grip():
    """Concave mu(N) → uneven loading must reduce total grip vs equal load."""
    car = Vehicle()
    v = 50.0
    a_grip_equal     = car.a_grip(v, a_long=0.0,  a_lat=0.0)
    a_grip_braking   = car.a_grip(v, a_long=-8.0, a_lat=0.0)
    a_grip_cornering = car.a_grip(v, a_long=0.0,  a_lat=15.0)
    assert a_grip_braking   < a_grip_equal
    assert a_grip_cornering < a_grip_equal


def test_higher_cg_reduces_cornering_speed():
    """Setup change you can taste: raise the CG, corner speeds drop."""
    low  = Vehicle(cg_height=0.20)
    high = Vehicle(cg_height=0.60)
    R = 30.0
    v_low  = low.max_cornering_speed(1.0 / R)
    v_high = high.max_cornering_speed(1.0 / R)
    assert v_high < v_low


def test_no_negative_loads_under_extreme_input():
    """At absurd accel, inside-rear can lift off (load=0) but never go negative."""
    car = Vehicle()
    fl, fr, rl, rr = car.wheel_loads(50.0, a_long=-30.0, a_lat=40.0)
    for f in (fl, fr, rl, rr):
        assert f >= 0.0
