"""Advanced tire model tests: slip-ratio MF, combined slip, operating window."""

import math
import pytest

from physics import Tire


# ---------- longitudinal Magic Formula ----------

def test_longitudinal_zero_slip_zero_force():
    t = Tire()
    assert t.longitudinal_force(0.0, 4000) == pytest.approx(0.0, abs=1e-9)


def test_longitudinal_is_odd_in_slip_ratio():
    t = Tire()
    for k in (0.02, 0.05, 0.10, 0.20):
        assert t.longitudinal_force(-k, 4000) == pytest.approx(
            -t.longitudinal_force(k, 4000), rel=1e-9
        )


def test_longitudinal_peak_equals_mu_long_times_fz():
    t = Tire(mu_peak=1.65, n_ref=4000)
    fz = 4000
    k_peak = t.peak_slip_ratio(fz)
    f_peak = t.longitudinal_force(k_peak, fz)
    assert f_peak == pytest.approx(t.mu_long_at(fz) * fz, rel=0.02)


def test_longitudinal_peak_around_10_percent_slip():
    """Real tires peak around κ ≈ 0.08–0.15."""
    t = Tire()
    k_peak = t.peak_slip_ratio(4000)
    assert 0.05 < k_peak < 0.25


# ---------- combined slip ----------

def test_combined_with_zero_slip_ratio_equals_pure_lateral():
    t = Tire()
    fz = 4000
    a = math.radians(5)
    fx, fy = t.combined_force(a, 0.0, fz)
    assert fy == pytest.approx(t.lateral_force(a, fz), rel=1e-6)
    assert fx == pytest.approx(0.0, abs=1e-6)


def test_combined_with_zero_slip_angle_equals_pure_longitudinal():
    t = Tire()
    fz = 4000
    k = 0.10
    fx, fy = t.combined_force(0.0, k, fz)
    assert fx == pytest.approx(t.longitudinal_force(k, fz), rel=1e-6)
    assert fy == pytest.approx(0.0, abs=1e-6)


def test_combined_reduces_lateral_when_braking_simultaneously():
    """At fixed lateral slip, increasing slip ratio must NOT increase Fy."""
    t = Tire()
    fz = 4000
    a = math.radians(5)
    fy_pure   = t.combined_force(a, 0.0,  fz)[1]
    fy_small  = t.combined_force(a, 0.05, fz)[1]
    fy_large  = t.combined_force(a, 0.15, fz)[1]
    assert fy_pure >= fy_small >= fy_large


def test_combined_force_stays_inside_friction_envelope():
    """sqrt(Fx^2 + Fy^2) must not exceed the lateral peak force at this load."""
    t = Tire()
    fz = 4000
    fy_max = t.mu_at(fz) * fz
    for a_deg in (2, 5, 8, 12):
        for k in (0.02, 0.05, 0.10, 0.15):
            fx, fy = t.combined_force(math.radians(a_deg), k, fz)
            mag = math.hypot(fx, fy)
            # Allow small numerical slop and the small lat/long mu asymmetry
            assert mag <= fy_max * 1.05


# ---------- operating point (pressure / temperature / camber) ----------

def test_defaults_are_no_op():
    """At default operating point, factors must be 1.0 → mu unchanged."""
    t = Tire(mu_peak=1.65)
    assert t._operating_factor() == pytest.approx(1.0)
    assert t._camber_factor_lat() == pytest.approx(1.0)
    # mu_at at N_ref should equal mu_peak
    assert t.mu_at(t.n_ref) == pytest.approx(1.65, rel=1e-9)


def test_pressure_off_optimum_reduces_mu():
    base = Tire(mu_peak=1.65)
    low  = Tire(mu_peak=1.65, pressure_kpa=120.0)   # under-inflated
    high = Tire(mu_peak=1.65, pressure_kpa=220.0)   # over-inflated
    fz = 4000
    assert low.mu_at(fz)  < base.mu_at(fz)
    assert high.mu_at(fz) < base.mu_at(fz)


def test_pressure_falloff_is_parabolic():
    """Equal offsets in either direction should give equal mu drops."""
    base = Tire(mu_peak=1.65)
    fz = 4000
    delta = 40.0
    low  = Tire(mu_peak=1.65, pressure_kpa=base.pressure_opt_kpa - delta)
    high = Tire(mu_peak=1.65, pressure_kpa=base.pressure_opt_kpa + delta)
    assert low.mu_at(fz) == pytest.approx(high.mu_at(fz), rel=1e-6)


def test_temperature_off_optimum_reduces_mu():
    cold = Tire(mu_peak=1.65, temperature_c=50.0)
    hot  = Tire(mu_peak=1.65, temperature_c=140.0)
    base = Tire(mu_peak=1.65)
    fz = 4000
    assert cold.mu_at(fz) < base.mu_at(fz)
    assert hot.mu_at(fz)  < base.mu_at(fz)


def test_camber_lateral_vs_longitudinal_tradeoff():
    """Negative camber from zero degrades longitudinal grip even at optimal
    camber for lateral. This proves the lat/long camber split is wired."""
    t = Tire(mu_peak=1.65, camber_deg=-3.0, camber_opt_deg=-3.0)
    fz = 4000
    # lateral factor should be 1.0 (we're at lateral optimum)
    assert t._camber_factor_lat() == pytest.approx(1.0)
    # longitudinal factor < 1.0 (we're not at zero camber)
    assert t._camber_factor_long() < 1.0
