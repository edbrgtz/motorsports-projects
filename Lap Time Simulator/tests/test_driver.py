"""Tests for the driver model (Milestone 9)."""

import math
import numpy as np
import pytest

from physics import Vehicle
from track import Track
from main import simulate
import driver as drv


def _short_track() -> Track:
    """Short, simple track with one corner — fast tests."""
    d = np.arange(0.0, 1500.0, 1.0)
    k = np.zeros_like(d)
    k[600:700] = 0.04
    return Track(name="t", distance=d, curvature=k)


def _car() -> Vehicle:
    return Vehicle()


# ---------- presets ----------

def test_optimal_driver_does_not_change_lap_time():
    """Driver.OPTIMAL with all knobs = 1.0 must match a no-driver baseline."""
    track = _short_track()
    car = _car()
    sim_default = simulate(track, car)                 # default = OPTIMAL
    sim_explicit = simulate(track, car, driver=drv.OPTIMAL)
    assert sim_default["lap_time"] == pytest.approx(
        sim_explicit["lap_time"], rel=1e-9
    )


def test_lap_time_order_optimal_pro_amateur_beginner():
    """Skill ordering should map to lap-time ordering."""
    track = _short_track()
    car = _car()
    laps = [simulate(track, car, driver=d)["lap_time"]
            for d in (drv.OPTIMAL, drv.PRO, drv.AMATEUR, drv.BEGINNER)]
    assert laps[0] < laps[1] < laps[2] < laps[3]


# ---------- individual knobs ----------

def test_lower_brake_efficiency_means_slower_lap():
    track = _short_track()
    car = _car()
    good = drv.Driver("good", brake_efficiency=1.00,
                      throttle_aggression=1.00, cornering_aggression=1.00)
    weak = drv.Driver("weak", brake_efficiency=0.60,
                      throttle_aggression=1.00, cornering_aggression=1.00)
    assert simulate(track, car, driver=weak)["lap_time"] \
        > simulate(track, car, driver=good)["lap_time"]


def test_lower_throttle_aggression_reduces_post_corner_top_speed():
    """Weaker throttle => slower acceleration out of corners. Compare the
    speed at the end of the straight (i.e. after the car has had to recover
    from the corner) so we're measuring real terminal speed, not the
    forward-pass initial condition at v_max."""
    track = _short_track()
    car = Vehicle(v_max=200.0)
    good = drv.Driver("g", brake_efficiency=1.0,
                      throttle_aggression=1.00, cornering_aggression=1.0)
    weak = drv.Driver("w", brake_efficiency=1.0,
                      throttle_aggression=0.50, cornering_aggression=1.0)
    v_good_end = simulate(track, car, driver=good)["speed"][-1]
    v_weak_end = simulate(track, car, driver=weak)["speed"][-1]
    assert v_weak_end < v_good_end


def test_lower_cornering_aggression_reduces_min_speed():
    """Timid cornering => slower through the apex."""
    track = _short_track()
    car = _car()
    good = drv.Driver("g", brake_efficiency=1.0,
                      throttle_aggression=1.0, cornering_aggression=1.00)
    weak = drv.Driver("w", brake_efficiency=1.0,
                      throttle_aggression=1.0, cornering_aggression=0.70)
    sim_good = simulate(track, car, driver=good)
    sim_weak = simulate(track, car, driver=weak)
    # Compare apex speed (min around the corner)
    apex_idx = slice(620, 680)
    assert sim_weak["speed"][apex_idx].min() < sim_good["speed"][apex_idx].min()


# ---------- Monte Carlo perturbation ----------

def test_perturbed_with_zero_sigma_returns_same_driver():
    d = drv.PRO
    d2 = d.perturbed(np.random.default_rng(0))
    # PRO has sigma=0.01 so values will jitter slightly — make a fresh
    # driver with sigma=0 for the strict-equality test
    pure = drv.Driver("p", brake_efficiency=0.9, throttle_aggression=0.9,
                      cornering_aggression=0.9, consistency_sigma=0.0)
    p2 = pure.perturbed(np.random.default_rng(0))
    assert p2 is pure or (
        p2.brake_efficiency == pure.brake_efficiency
        and p2.throttle_aggression == pure.throttle_aggression
        and p2.cornering_aggression == pure.cornering_aggression
    )


def test_perturbed_with_positive_sigma_jitters():
    """consistency_sigma > 0 should produce varying parameter values."""
    d = drv.Driver("d", brake_efficiency=0.9, throttle_aggression=0.9,
                   cornering_aggression=0.9, consistency_sigma=0.05)
    rng = np.random.default_rng(7)
    samples = [d.perturbed(rng) for _ in range(20)]
    bes = [s.brake_efficiency for s in samples]
    assert np.std(bes) > 0.001


def test_perturbed_clamps_to_valid_range():
    """Jittered driver knobs must stay in (0, 1.05]."""
    d = drv.Driver("d", brake_efficiency=0.5, throttle_aggression=0.5,
                   cornering_aggression=0.5, consistency_sigma=2.0)  # huge sigma
    rng = np.random.default_rng(11)
    for _ in range(50):
        p = d.perturbed(rng)
        assert 0.1 <= p.brake_efficiency <= 1.05
        assert 0.1 <= p.throttle_aggression <= 1.05
        assert 0.1 <= p.cornering_aggression <= 1.05
