"""Tests for the Pacejka tire model (Milestone 5)."""

import math
import numpy as np
import pytest

from physics import Tire, Vehicle


# ---------- load curve ----------

def test_mu_at_reference_load_equals_mu_peak():
    t = Tire(mu_peak=1.70, n_ref=4000, load_sens_k1=0.10)
    assert t.mu_at(4000) == pytest.approx(1.70, rel=1e-6)


def test_mu_decreases_with_load():
    t = Tire(mu_peak=1.70, n_ref=4000, load_sens_k1=0.10)
    mu_low  = t.mu_at(2000)
    mu_ref  = t.mu_at(4000)
    mu_high = t.mu_at(8000)
    assert mu_low > mu_ref > mu_high


def test_mu_floor_clamp():
    """At absurd loads mu_at must never go negative or NaN."""
    t = Tire(mu_peak=1.70, n_ref=4000, load_sens_k1=0.5, load_sens_k2=0.1)
    assert t.mu_at(50_000) >= 0.1
    assert math.isfinite(t.mu_at(50_000))


# ---------- Magic Formula ----------

def test_zero_slip_gives_zero_lateral_force():
    t = Tire()
    assert t.lateral_force(0.0, 4000) == pytest.approx(0.0, abs=1e-9)


def test_force_is_odd_in_slip_angle():
    """F_y(-α) == -F_y(α). Mirror symmetry of the Magic Formula."""
    t = Tire()
    for a_deg in (1, 3, 5, 8, 12):
        a = math.radians(a_deg)
        assert t.lateral_force(-a, 4000) == pytest.approx(
            -t.lateral_force(a, 4000), rel=1e-9
        )


def test_force_saturates_above_peak_slip():
    """Past the peak slip angle, force decreases (or stays below peak)."""
    t = Tire()
    fz = 4000
    peak_alpha = t.peak_slip_angle_rad(fz)
    f_peak = t.lateral_force(peak_alpha, fz)
    f_past = t.lateral_force(peak_alpha + math.radians(5), fz)
    assert f_past <= f_peak


def test_peak_force_is_mu_times_fz():
    """At peak slip, F_y ≈ mu_peak(F_z) · F_z (within ~2%)."""
    t = Tire(mu_peak=1.70, n_ref=4000, load_sens_k1=0.10)
    for fz in (2000, 4000, 6000):
        peak_alpha = t.peak_slip_angle_rad(fz)
        f_peak = t.lateral_force(peak_alpha, fz)
        expected = t.mu_at(fz) * fz
        assert f_peak == pytest.approx(expected, rel=0.02)


# ---------- Vehicle integration ----------

def test_vehicle_auto_builds_tire_from_legacy_args():
    """Old Vehicle(mu0=..., load_sens_exp=...) calls must still work."""
    car = Vehicle(mu0=1.65, load_sens_exp=0.10, n_ref=4500)
    assert car.tire is not None
    assert car.tire.mu_peak == 1.65
    assert car.tire.n_ref == 4500


def test_vehicle_accepts_explicit_tire():
    custom = Tire(mu_peak=1.95, load_sens_k1=0.15)
    car = Vehicle(tire=custom)
    assert car.tire is custom
    assert car.tire.mu_peak == 1.95


def test_vehicle_mu_at_uses_tire():
    car = Vehicle(mu0=1.65)
    # mu_at at low speed should equal the Tire's mu at static load
    mu_sim = car.mu_at(10.0)
    fz_static = car.normal_load(10.0) / 4
    mu_direct = car.tire.mu_at(fz_static)
    assert mu_sim == pytest.approx(mu_direct, rel=1e-9)
