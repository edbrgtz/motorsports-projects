"""Tests for the Telemetry module (Milestone 8)."""

import math
import numpy as np
import pytest

from telemetry import Telemetry, import_motec_csv


def _make_tele(n: int = 500) -> Telemetry:
    d = np.linspace(0, 1000, n)
    v = np.full(n, 50.0)  # constant 50 m/s
    return Telemetry(
        name="test", lap_time_s=20.0,
        vehicle_name="testcar", track_name="testtrack",
        time=np.cumsum(np.diff(d, prepend=d[0]) / v),
        distance=d, speed=v,
        throttle=np.full(n, 0.7),
        brake=np.zeros(n, dtype=int),
        gear=np.full(n, 5, dtype=int),
        rpm=np.full(n, 10000.0),
        lat_g=np.zeros(n),
        long_g=np.zeros(n),
    )


# ---------- CSV round-trip ----------

def test_csv_roundtrip_preserves_data(tmp_path):
    t = _make_tele()
    p = tmp_path / "out.csv"
    t.to_csv(p)
    t2 = Telemetry.from_csv(p)

    assert t2.name == t.name
    assert t2.vehicle_name == t.vehicle_name
    assert t2.track_name == t.track_name
    assert t2.lap_time_s == pytest.approx(t.lap_time_s, rel=1e-9)
    assert np.allclose(t2.distance, t.distance)
    assert np.allclose(t2.speed, t.speed)
    assert np.allclose(t2.throttle, t.throttle)
    assert np.array_equal(t2.brake, t.brake)
    assert np.array_equal(t2.gear, t.gear)
    assert np.allclose(t2.rpm, t.rpm)


def test_csv_roundtrip_with_optional_channels(tmp_path):
    t = _make_tele(n=100)
    t.x = np.linspace(0, 100, 100)
    t.y = np.zeros(100)
    t.fz_fl = np.full(100, 2000.0)
    t.fz_fr = np.full(100, 2000.0)
    t.fz_rl = np.full(100, 2500.0)
    t.fz_rr = np.full(100, 2500.0)
    p = tmp_path / "out.csv"
    t.to_csv(p)
    t2 = Telemetry.from_csv(p)
    assert np.allclose(t2.x, t.x)
    assert np.allclose(t2.fz_rl, t.fz_rl)


# ---------- sector analysis ----------

def test_sector_times_sum_to_lap_time():
    t = _make_tele(n=1000)
    sectors = t.sector_times(3)
    assert sum(sectors) == pytest.approx(t.time[-1] - t.time[0], rel=1e-3)


def test_sector_times_three_equal_for_constant_speed():
    t = _make_tele(n=999)  # cleanly divisible
    s1, s2, s3 = t.sector_times(3)
    # All three should be ~equal at constant speed
    assert s1 == pytest.approx(s2, rel=0.02)
    assert s2 == pytest.approx(s3, rel=0.02)


# ---------- delta time ----------

def test_delta_time_zero_for_identical_telemetries():
    t = _make_tele()
    delta = t.delta_time(t)
    assert np.allclose(delta, 0.0)


def test_delta_time_positive_when_self_is_slower():
    fast = _make_tele(); fast.speed = np.full_like(fast.speed, 60.0)
    fast.time = np.cumsum(np.diff(fast.distance, prepend=fast.distance[0])
                          / fast.speed)
    slow = _make_tele(); slow.speed = np.full_like(slow.speed, 50.0)
    slow.time = np.cumsum(np.diff(slow.distance, prepend=slow.distance[0])
                          / slow.speed)
    delta = slow.delta_time(fast)  # slow - fast
    assert (delta[10:] > 0).all()  # everywhere after the start, slow is behind


# ---------- MoTeC importer (basic) ----------

def test_motec_importer_parses_synthetic_csv(tmp_path):
    """Build a minimal MoTeC-shaped CSV and check the importer maps channels."""
    csv = tmp_path / "fake.csv"
    csv.write_text(
        "# Some header line\n"
        "# Vehicle: Test\n"
        '"Time","Distance","Ground Speed","Throttle","Brake","Gear","Engine RPM"\n'
        "0.0,0.0,0.0,0.0,0.0,1,3000\n"
        "1.0,30.0,108.0,80.0,0.0,3,9000\n"
        "2.0,90.0,216.0,100.0,0.0,5,11000\n"
        "3.0,160.0,180.0,0.0,80.0,4,9000\n"
    )
    t = import_motec_csv(csv, speed_units="kmh")
    assert len(t.speed) == 4
    # 108 km/h -> 30 m/s
    assert t.speed[1] == pytest.approx(30.0, rel=1e-6)
    # throttle in 0-1 (was 0-100)
    assert t.throttle.max() == pytest.approx(1.0)
    assert t.brake[3] == 1
    assert t.gear[2] == 5
