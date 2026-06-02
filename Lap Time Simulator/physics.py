"""Vehicle physics for a quasi-steady-state lap time simulator.

Now models:
  - Aerodynamic drag and downforce
  - Tire load sensitivity: mu(N) = mu0 * (N / N_ref) ** -k
  - Engine torque/power curve indexed by rpm
  - Gearbox + final drive + tire radius -> wheel force at any road speed
  - Friction-ellipse combined grip
"""

from dataclasses import dataclass, field
import math
from typing import Sequence
import numpy as np

G = 9.81
RHO_AIR = 1.225


# ---------- tire ----------

@dataclass
class Tire:
    """Pacejka-style tire model with operating-point sensitivity.

    Three layers:
    1. Peak grip vs vertical load: mu_peak(N) — load sensitivity (power law).
    2. Lateral + longitudinal Magic Formula curves (slip angle, slip ratio).
    3. Operating-point modifiers (pressure, temperature, camber) that
       parabolically reduce mu_peak as you move off optimum.

    Combined slip is handled with a friction-ellipse projection — when both
    slip angle and slip ratio are present, each force is reduced by the
    fraction of the friction budget the other axis is using.
    """
    mu_peak:        float = 1.65
    n_ref:          float = 4_000.0
    load_sens_k1:   float = 0.10
    load_sens_k2:   float = 0.0    # reserved

    # Lateral Magic Formula
    B: float = 10.0
    C: float = 1.40
    E: float = -0.20

    # Longitudinal Magic Formula (slip ratio κ)
    Bx: float = 12.0
    Cx: float = 1.65
    Ex: float = -0.10

    # Operating point — at defaults each factor = 1.0 (no-op)
    pressure_kpa:       float = 170.0   # hot running pressure
    pressure_opt_kpa:   float = 170.0
    pressure_sens:      float = 3.0e-5  # parabolic per kPa^2 off optimum

    temperature_c:      float = 95.0    # carcass temperature
    temperature_opt_c:  float = 95.0
    temperature_sens:   float = 2.0e-4  # parabolic per °C^2 off optimum

    camber_deg:         float = -2.5    # static camber (negative is inward at top)
    camber_opt_deg:     float = -2.5
    camber_sens_lat:    float = 5.0e-3  # lateral mu drop per deg^2 off optimum
    camber_sens_long:   float = 2.0e-3  # longitudinal mu drop per deg from zero

    # ---------- operating-point factors ----------
    def _operating_factor(self) -> float:
        """Pressure & temperature combined factor (applies to lat + long)."""
        dp = self.pressure_kpa - self.pressure_opt_kpa
        dT = self.temperature_c - self.temperature_opt_c
        return max(0.5,
                   1.0
                   - self.pressure_sens * dp * dp
                   - self.temperature_sens * dT * dT)

    def _camber_factor_lat(self) -> float:
        dg = self.camber_deg - self.camber_opt_deg
        return max(0.5, 1.0 - self.camber_sens_lat * dg * dg)

    def _camber_factor_long(self) -> float:
        # Optimum F_x is at zero camber (full contact patch). Negative camber
        # progressively shrinks the contact patch, hurting longitudinal grip.
        return max(0.5, 1.0 - self.camber_sens_long * self.camber_deg ** 2)

    def effective_mu_peak_lat(self) -> float:
        return self.mu_peak * self._operating_factor() * self._camber_factor_lat()

    def effective_mu_peak_long(self) -> float:
        return self.mu_peak * self._operating_factor() * self._camber_factor_long()

    # ---------- mu vs load ----------
    def mu_at(self, fz: float) -> float:
        """Effective peak lateral mu at vertical load fz. Used by the lap solver."""
        rel = max(fz, 1.0) / max(self.n_ref, 1.0)
        mu = self.effective_mu_peak_lat() * rel ** (-self.load_sens_k1)
        return max(mu, 0.1)

    def mu_long_at(self, fz: float) -> float:
        rel = max(fz, 1.0) / max(self.n_ref, 1.0)
        mu = self.effective_mu_peak_long() * rel ** (-self.load_sens_k1)
        return max(mu, 0.1)

    # ---------- pure-slip Magic Formula ----------
    def lateral_force(self, slip_angle_rad: float, fz: float) -> float:
        D = self.mu_at(fz) * fz
        a = slip_angle_rad
        Ba = self.B * a
        return D * math.sin(self.C * math.atan(Ba - self.E * (Ba - math.atan(Ba))))

    def longitudinal_force(self, slip_ratio: float, fz: float) -> float:
        D = self.mu_long_at(fz) * fz
        k = slip_ratio
        Bk = self.Bx * k
        return D * math.sin(self.Cx * math.atan(Bk - self.Ex * (Bk - math.atan(Bk))))

    # ---------- peak-finding helpers ----------
    def peak_slip_angle_rad(self, fz: float) -> float:
        lo, hi = 1e-4, math.radians(30)
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if self.lateral_force(mid + 1e-4, fz) > self.lateral_force(mid, fz):
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    def peak_slip_ratio(self, fz: float) -> float:
        lo, hi = 1e-4, 0.5
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if self.longitudinal_force(mid + 1e-4, fz) > self.longitudinal_force(mid, fz):
                lo = mid
            else:
                hi = mid
        return 0.5 * (lo + hi)

    # ---------- combined slip (friction ellipse projection) ----------
    def combined_force(self, slip_angle_rad: float, slip_ratio: float,
                       fz: float) -> tuple[float, float]:
        """Return (F_x, F_y) under combined slip.

        Approach: compute each pure-slip force, then scale each by the
        fraction of friction budget the OTHER axis is currently using.
        This is the classic friction-ellipse coupling — braking while
        turning eats into lateral grip and vice versa.
        """
        fy_pure = self.lateral_force(slip_angle_rad, fz)
        fx_pure = self.longitudinal_force(slip_ratio, fz)
        fy_max  = self.mu_at(fz)      * fz
        fx_max  = self.mu_long_at(fz) * fz

        # Friction-ellipse usage: how much of each axis's budget is in use
        ux = abs(fx_pure) / max(fx_max, 1e-9)
        uy = abs(fy_pure) / max(fy_max, 1e-9)
        # When both axes demand, scale each by the remaining envelope on the
        # other axis. Symmetric so neither double-counts.
        fy_used = fy_pure * math.sqrt(max(0.0, 1.0 - ux * ux))
        fx_used = fx_pure * math.sqrt(max(0.0, 1.0 - uy * uy))
        return fx_used, fy_used


# ---------- engine + drivetrain ----------

@dataclass
class Engine:
    """Discrete (rpm, power_W) curve. Linearly interpolated."""
    rpm:   Sequence[float] = (3000, 4000, 5000, 6000, 7000, 8000, 9000, 10000)
    power: Sequence[float] = (120e3, 180e3, 240e3, 300e3, 340e3, 360e3, 350e3, 320e3)
    rpm_redline: float = 10_000.0
    rpm_idle:    float = 3_000.0

    def power_at(self, rpm: float) -> float:
        rpm = max(self.rpm_idle, min(self.rpm_redline, rpm))
        return float(np.interp(rpm, self.rpm, self.power))

    def torque_at(self, rpm: float) -> float:
        omega = rpm * 2 * math.pi / 60.0
        return self.power_at(rpm) / max(omega, 1e-3)


@dataclass
class Drivetrain:
    """Gearbox + final drive + tire radius. Picks the gear that yields max
    wheel force at the current road speed (without exceeding redline)."""
    gear_ratios: Sequence[float] = (3.20, 2.10, 1.55, 1.25, 1.05, 0.90, 0.78)
    final_drive: float = 3.50
    tire_radius_m: float = 0.330  # ~ 305/30 R18
    efficiency:    float = 0.93

    def wheel_speed_to_rpm(self, v_ms: float, gear_ratio: float) -> float:
        wheel_omega = v_ms / max(self.tire_radius_m, 1e-6)  # rad/s
        engine_omega = wheel_omega * gear_ratio * self.final_drive
        return engine_omega * 60.0 / (2 * math.pi)

    def wheel_force(self, v_ms: float, engine: Engine) -> float:
        return self.select_gear(v_ms, engine)[0]

    def select_gear(self, v_ms: float, engine: Engine) -> tuple[float, int, float]:
        """Pick the gear that maximizes wheel force at this road speed.

        Returns (wheel_force_N, gear_index_1_based, rpm). When the lowest
        gear's wheel-coupled RPM is below idle, model a slipping clutch:
        the engine sits at idle and the wheel torque is engine_torque /
        slip_ratio. This lets the car accelerate from rest the way a real
        car does.
        """
        best_force = 0.0
        best_gear = 0
        best_rpm = 0.0
        for i, gr in enumerate(self.gear_ratios, start=1):
            rpm_wheel = self.wheel_speed_to_rpm(v_ms, gr)
            if rpm_wheel > engine.rpm_redline:
                continue
            # Clutch slip: if the wheel-coupled RPM is below idle, the
            # engine runs at idle and the clutch slips. Effective engine
            # RPM for torque lookup is max(rpm_wheel, rpm_idle).
            rpm = max(rpm_wheel, engine.rpm_idle)
            torque_eng = engine.torque_at(rpm)
            torque_wheel = torque_eng * gr * self.final_drive * self.efficiency
            force = torque_wheel / max(self.tire_radius_m, 1e-6)
            if force > best_force:
                best_force = force
                best_gear = i
                best_rpm = rpm
        return best_force, best_gear, best_rpm


# ---------- vehicle ----------

@dataclass
class Vehicle:
    name: str = "Generic GT3"
    mass: float = 1300.0
    cd_a: float = 1.10
    cl_a: float = 3.20

    # Legacy tire shorthand (synthesized into a Tire if `tire` is None)
    mu0: float = 1.65
    load_sens_exp: float = 0.10
    n_ref: float = 4_000.0

    brake_force_max: float = 60_000.0
    v_max: float = 95.0  # m/s clamp

    # Chassis geometry (Milestone 6 — weight transfer)
    wheelbase:           float = 2.65   # m, axle-to-axle
    track_width:         float = 1.65   # m, average of front/rear
    cg_height:           float = 0.40   # m, height of center of gravity
    weight_dist_front:   float = 0.50   # fraction of static load on front axle
    aero_balance_front:  float = 0.50   # fraction of downforce on front axle

    engine: Engine = field(default_factory=Engine)
    drivetrain: Drivetrain = field(default_factory=Drivetrain)
    tire: "Tire | None" = None  # populated in __post_init__ if None

    def __post_init__(self) -> None:
        if self.tire is None:
            # Map the old power-law exponent to a Pacejka linear k1 at N_ref.
            # The two curves agree at N_ref and differ further out — close
            # enough that all old tests keep their answers within tolerance.
            self.tire = Tire(
                mu_peak=self.mu0,
                n_ref=self.n_ref,
                load_sens_k1=self.load_sens_exp,
                load_sens_k2=0.0,
            )

    # ---------- aero ----------
    def drag(self, v: float) -> float:
        return 0.5 * RHO_AIR * self.cd_a * v * v

    def downforce(self, v: float) -> float:
        return 0.5 * RHO_AIR * self.cl_a * v * v

    def normal_load(self, v: float) -> float:
        return self.mass * G + self.downforce(v)

    # ---------- chassis / weight transfer ----------
    def wheel_loads(self, v: float, a_long: float = 0.0,
                    a_lat: float = 0.0) -> tuple[float, float, float, float]:
        """Per-tire vertical loads (FL, FR, RL, RR) in N.

        Convention: 'turning left' so R is outside. Magnitude only — sign of
        a_lat doesn't change lap time on a point-mass model.

        a_long positive = accelerating (transfers load to rear).
        a_long negative = braking      (transfers load to front).
        """
        m = self.mass
        df = self.downforce(v)
        # Axle static + aero loads
        front_axle = m * G * self.weight_dist_front + df * self.aero_balance_front
        rear_axle  = m * G * (1 - self.weight_dist_front) + df * (1 - self.aero_balance_front)

        # Longitudinal transfer: positive a_long shifts load front -> rear
        dW_long = m * a_long * self.cg_height / max(self.wheelbase, 1e-3)
        front_axle -= dW_long
        rear_axle  += dW_long

        # Lateral transfer: outside gains, inside loses. Split per axle by
        # static weight distribution (a simplification — real cars set this
        # via roll-bar balance; this gives the same total).
        dW_lat = m * abs(a_lat) * self.cg_height / max(self.track_width, 1e-3)
        dW_lat_front = dW_lat * self.weight_dist_front
        dW_lat_rear  = dW_lat * (1 - self.weight_dist_front)

        # Per-tire (L = inside, R = outside under our convention).
        # When the inside tire wants to go below zero (lifts off the road),
        # clamp to zero AND give the remaining axle load to the outside —
        # the axle total must stay equal to the static axle load.
        def _split(axle: float, dW: float) -> tuple[float, float]:
            inside  = axle / 2 - dW
            outside = axle / 2 + dW
            if inside < 0:
                outside += inside  # inside is negative; this subtracts magnitude
                inside = 0.0
            if outside < 0:
                inside += outside
                outside = 0.0
            return max(0.0, inside), max(0.0, outside)

        FL, FR = _split(front_axle, dW_lat_front)
        RL, RR = _split(rear_axle,  dW_lat_rear)
        return FL, FR, RL, RR

    # ---------- tire grip ----------
    def mu_at(self, v: float) -> float:
        """Effective mu at current speed assuming no weight transfer.
        Equally-loaded tires — kept for back-compat with tests/visualizations."""
        n_per_tire = self.normal_load(v) / 4.0
        return self.tire.mu_at(n_per_tire)

    def a_grip(self, v: float, a_long: float = 0.0, a_lat: float = 0.0) -> float:
        """Available grip per unit mass at current state, summing per-tire
        mu(F_z) · F_z under weight transfer. Concave mu(F_z) means uneven
        loading from transfer always reduces this vs the equal-load case."""
        loads = self.wheel_loads(v, a_long, a_lat)
        total_grip = sum(self.tire.mu_at(fz) * fz for fz in loads)
        return total_grip / self.mass

    # ---------- speed/accel limits ----------
    def max_cornering_speed(self, curvature: float) -> float:
        """Corner-limit speed, accounting for both downforce and lateral
        weight transfer (which spreads load unevenly across tires, costing
        total grip via the concave mu(F_z) curve).

        At steady-state in a corner: a_long ≈ 0, so only lateral transfer
        applies. Solve by fixed-point on v.
        """
        if curvature <= 1e-6:
            return self.v_max
        v = math.sqrt(self.mu0 * G / curvature)
        for _ in range(30):
            a_lat = curvature * v * v
            a_grip_max = self.a_grip(v, a_long=0.0, a_lat=a_lat)
            if a_grip_max <= 0:
                return self.v_max
            v_new = math.sqrt(a_grip_max / curvature)
            if abs(v_new - v) < 1e-3:
                v = v_new
                break
            v = v_new
        return min(v, self.v_max)

    def max_longitudinal_accel(self, v: float, curvature: float = 0.0) -> float:
        """Max forward accel — accounts for friction ellipse + weight transfer.

        Iterates: estimate a_long with no transfer, recompute with that
        transfer in play, converge. Usually 2-3 passes is plenty."""
        v_eff = max(v, 1.0)
        f_engine = self.drivetrain.wheel_force(v_eff, self.engine)
        a_lat = curvature * v * v
        drag_a = self.drag(v) / self.mass

        a_long = 0.0
        for _ in range(6):
            a_grip = self.a_grip(v, a_long=a_long, a_lat=a_lat)
            if a_lat >= a_grip:
                return 0.0
            a_long_grip = math.sqrt(a_grip * a_grip - a_lat * a_lat)
            f_drive = min(f_engine, self.mass * a_long_grip)
            a_long_new = f_drive / self.mass - drag_a
            if abs(a_long_new - a_long) < 1e-3:
                a_long = a_long_new
                break
            a_long = a_long_new
        return a_long

    def max_longitudinal_decel(self, v: float, curvature: float = 0.0) -> float:
        """Max braking decel (positive). Iterates on weight transfer just
        like max_longitudinal_accel — under braking, load shifts forward,
        front tires gain grip, rear lose."""
        a_lat = curvature * v * v
        drag_a = self.drag(v) / self.mass

        decel = 0.0
        for _ in range(6):
            # negative a_long = braking (forward transfer)
            a_grip = self.a_grip(v, a_long=-decel, a_lat=a_lat)
            if a_lat >= a_grip:
                return 0.0
            a_long_grip = math.sqrt(a_grip * a_grip - a_lat * a_lat)
            f_brake = min(self.mass * a_long_grip, self.brake_force_max)
            decel_new = f_brake / self.mass + drag_a
            if abs(decel_new - decel) < 1e-3:
                decel = decel_new
                break
            decel = decel_new
        return decel
