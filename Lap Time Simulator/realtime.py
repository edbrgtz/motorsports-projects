"""Real-time bicycle-model integrator (Milestone 10).

The QSS solver in main.py is post-hoc: it computes an entire optimal lap at
once. This module is the opposite — at each frame, given the car's state
and the driver's inputs (throttle, brake, steering), it advances by dt.

That makes interactive driving possible. The vehicle physics (drive force,
brake force, friction-circle grip envelope) come from the same `Vehicle`
class used by QSS, so the car here behaves exactly like the car the
calibrated F1_2024 preset describes.
"""

from __future__ import annotations
from dataclasses import dataclass
import math
import numpy as np

from physics import Vehicle, G


@dataclass
class CarState:
    x: float = 0.0          # world position, m
    y: float = 0.0
    heading: float = 0.0    # radians, 0 = +x axis
    v: float = 0.0          # forward speed, m/s
    # Derived (set by step)
    a_long: float = 0.0     # last applied longitudinal accel, m/s^2
    a_lat: float = 0.0      # last applied lateral accel, m/s^2
    gear: int = 0
    rpm: float = 0.0
    omega: float = 0.0      # yaw rate, rad/s
    distance: float = 0.0   # cumulative arc length traveled


# Steering input maps to a target curvature. At max steering input (±1), the
# car wants the tightest physically achievable turn at the current speed.
# Below the grip limit the curvature is the requested one; above it, the
# car understeers — actual curvature is clamped to what tires allow.
MAX_STEER_ANGLE_RAD = math.radians(30)  # comfortable steering range


class RealTimeCar:
    """Bicycle-model integrator wrapping a `Vehicle`."""

    def __init__(self, vehicle: Vehicle, state: CarState | None = None):
        self.vehicle = vehicle
        self.state = state or CarState()

    # ---------- main loop ----------
    def step(self, dt: float, throttle: float, brake: float,
             steering: float) -> CarState:
        """Advance the simulation by dt seconds.

        Inputs are clamped:
          throttle ∈ [0, 1]
          brake    ∈ [0, 1]
          steering ∈ [-1, 1]  (+ = left turn)
        """
        s = self.state
        v = s.v
        v_safe = max(v, 1e-3)
        throttle = max(0.0, min(1.0, float(throttle)))
        brake    = max(0.0, min(1.0, float(brake)))
        steering = max(-1.0, min(1.0, float(steering)))

        # ---- longitudinal force budget ----
        veh = self.vehicle
        drag_a = veh.drag(v) / veh.mass

        # Max drive force from drivetrain (engine + gear pick)
        f_drive_max, gear, rpm = veh.drivetrain.select_gear(v, veh.engine)
        f_drive = throttle * f_drive_max
        f_brake = brake * veh.brake_force_max

        # Net longitudinal acceleration (without friction-circle coupling yet)
        a_long_demand = (f_drive - f_brake) / veh.mass - drag_a

        # ---- lateral force budget ----
        # Steering input maps to a desired curvature. At v=0 we can't actually
        # turn the car (no lateral acceleration without speed); at higher v
        # the same steering produces tighter turns in path space, but we
        # clamp to the friction circle.
        if v_safe < 1.0:
            kappa_demand = 0.0
        else:
            # Treat steering as a fraction of max yaw rate at this speed.
            # max yaw rate = a_grip / v (from a_lat = kappa * v^2 = omega * v)
            # so kappa_max_speed_indep = a_grip / v^2
            a_grip = veh.a_grip(v, a_long=0.0, a_lat=0.0)
            kappa_max = a_grip / (v_safe * v_safe)
            kappa_demand = steering * kappa_max

        a_lat_demand = kappa_demand * v_safe * v_safe

        # ---- friction-circle clamp ----
        # Total available grip envelope:
        a_grip = veh.a_grip(v, a_long=a_long_demand, a_lat=a_lat_demand)
        # If demand vector exceeds the circle, scale both components down
        demand_mag = math.hypot(a_long_demand, a_lat_demand)
        if demand_mag > a_grip and demand_mag > 1e-6:
            scale = a_grip / demand_mag
            a_long = a_long_demand * scale
            a_lat  = a_lat_demand  * scale
        else:
            a_long = a_long_demand
            a_lat  = a_lat_demand

        # ---- integrate state ----
        omega = a_lat / v_safe if v_safe >= 1.0 else 0.0
        new_v = max(0.0, v + a_long * dt)
        new_heading = s.heading + omega * dt
        # Update X/Y using midpoint velocity for stability
        mid_v = 0.5 * (v + new_v)
        new_x = s.x + mid_v * math.cos(s.heading) * dt
        new_y = s.y + mid_v * math.sin(s.heading) * dt
        ds_step = mid_v * dt

        self.state = CarState(
            x=new_x, y=new_y, heading=new_heading, v=new_v,
            a_long=a_long, a_lat=a_lat,
            gear=gear, rpm=rpm, omega=omega,
            distance=s.distance + ds_step,
        )
        return self.state

    def reset(self, x: float = 0.0, y: float = 0.0,
              heading: float = 0.0, v: float = 0.0) -> None:
        self.state = CarState(x=x, y=y, heading=heading, v=v)


# ---------- track helpers ----------

def nearest_segment_distance(x: float, y: float,
                              track_x: np.ndarray,
                              track_y: np.ndarray) -> tuple[float, int]:
    """Return (perpendicular distance to nearest segment, index of segment)
    for the polyline (track_x, track_y)."""
    px = np.asarray(track_x)
    py = np.asarray(track_y)
    ax, ay = px[:-1], py[:-1]
    bx, by = px[1:],  py[1:]
    abx, aby = bx - ax, by - ay
    apx, apy = x - ax, y - ay
    ab2 = abx * abx + aby * aby
    ab2 = np.where(ab2 == 0, 1e-9, ab2)
    t = np.clip((apx * abx + apy * aby) / ab2, 0.0, 1.0)
    cx = ax + t * abx
    cy = ay + t * aby
    d = np.hypot(x - cx, y - cy)
    i = int(np.argmin(d))
    return float(d[i]), i


def is_on_track(x: float, y: float, track_x: np.ndarray, track_y: np.ndarray,
                track_width_m: float = 12.0) -> bool:
    """True if the car is within track_width/2 of the nearest segment."""
    d, _ = nearest_segment_distance(x, y, track_x, track_y)
    return d <= track_width_m / 2
