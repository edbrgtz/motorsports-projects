"""Lap time simulator entry point.

Quasi-steady-state solver:
  1. Compute v_corner(s) — max cornering speed at every point on the track.
  2. Forward pass — accelerate from each apex, capped by v_corner.
  3. Backward pass — brake into each apex, capped by v_corner.
  4. v(s) = min(forward, backward). Lap time = integral of ds / v.

Inputs:
  data/track_layout.csv     required: distance_m, curvature_1pm
  data/reference_lap.csv    optional: distance_m, x_m, y_m, speed_ms
                            (produced by fastf1_loader.py — used for plots
                             and sim-vs-real overlay)

Outputs:
  plots/speed_graph.png
  plots/track_map.png       (only if reference_lap.csv exists)
  plots/gg_diagram.png
"""

from pathlib import Path
import numpy as np
import pandas as pd

from physics import Vehicle, Engine, Drivetrain
from track import Track
from visualization import (
    plot_speed_trace, plot_track_map, plot_gg_diagram, plot_accel_trace,
    plot_powertrain_trace, plot_tire_curves, plot_combined_slip,
    plot_combined_slip_coupling, plot_tire_operating_window,
    plot_wheel_loads, plot_weight_transfer_diagram,
    plot_dashboard, plot_driver_comparison, plot_sector_analysis,
    plot_driver_grid,
)
import driver as drv


def f1_2024() -> Vehicle:
    """Rough F1-2024 spec — a starting point for calibration, not gospel."""
    return Vehicle(
        name="F1 2024 (rough)",
        mass=798, cd_a=1.30, cl_a=5.5,
        mu0=1.65, load_sens_exp=0.12, n_ref=4500,
        brake_force_max=80_000.0, v_max=100.0,
        # Real F1 chassis numbers — long wheelbase, very low CG, slight rear bias.
        wheelbase=3.60, track_width=1.60, cg_height=0.30,
        weight_dist_front=0.46, aero_balance_front=0.43,
        engine=Engine(
            rpm=[5000, 7000, 9000, 10500, 12000, 13500, 15000],
            power=[200e3, 350e3, 520e3, 650e3, 740e3, 770e3, 760e3],
            rpm_redline=15_000, rpm_idle=5_000,
        ),
        drivetrain=Drivetrain(
            # Longer gears + lower final drive — pulls RPM down from ~15k
            # to the 11-13k band where real F1 operates.
            gear_ratios=[2.65, 2.10, 1.75, 1.50, 1.30, 1.13, 0.99, 0.88],
            final_drive=3.30, tire_radius_m=0.36, efficiency=0.95,
        ),
    )


ROOT = Path(__file__).parent
TRACK_CSV = ROOT / "data" / "track_layout.csv"
REF_CSV   = ROOT / "data" / "reference_lap.csv"
PLOTS = ROOT / "plots"


# Phase codes for what limit is binding at each point on the lap
PHASE_ACCEL    = 0  # acceleration-limited (forward pass winning, below v_max)
PHASE_BRAKE    = 1  # braking-limited     (backward pass winning)
PHASE_CORNER   = 2  # cornering-limited   (lateral grip)
PHASE_TOPSPEED = 3  # at v_max clamp


def simulate(track: Track, vehicle: Vehicle, driver=None):
    """Forward/backward QSS solver with phase + powertrain trace.

    `driver` is an optional `driver.Driver` (defaults to the perfect-AI
    `Optimal`). It scales the achievable cornering speed, braking force,
    and traction force, and shifts the brake-application point later by
    `reaction_time_s * v` to model human input lag.

    Returns a SimResult dict with keys:
      speed, lap_time, phase, rpm, gear, throttle, wheel_loads.
    """
    from driver import OPTIMAL as _OPT
    if driver is None:
        driver = _OPT

    n = len(track.distance)
    ds = float(track.distance[1] - track.distance[0])

    # Cornering speed scaled by driver aggression (humans run below the limit)
    cornering_scale = float(driver.cornering_aggression)
    brake_scale     = float(driver.brake_efficiency)
    accel_scale     = float(driver.throttle_aggression)

    v_corner = np.array(
        [vehicle.max_cornering_speed(k) * cornering_scale
         for k in track.curvature]
    )

    # The driver scales DRIVE / BRAKE force, not net accel. So at terminal
    # speed where drive ≈ drag, scaling drive < 1 makes the car decelerate
    # (correct: weaker driver has lower top speed). Drag is physics — not
    # under driver control — so it's left unscaled.
    # Floor speed at 5 m/s (18 km/h). Below this the powertrain model
    # disengages (no gear's RPM above idle) and integration can stick at zero.
    # Real race laps never go below this anyway — even Monaco's slowest corner
    # is ~60 km/h. With Driver scaling this prevents the integration collapsing
    # in low-aggression scenarios.
    V_MIN = 5.0

    # Pre-cap v_corner so the driver's aggression scaling can't push corner
    # speeds below the engagement floor.
    v_corner = np.maximum(v_corner, V_MIN)

    v_fwd = v_corner.copy()
    for i in range(1, n):
        v_prev = v_fwd[i - 1]
        drag_a = vehicle.drag(v_prev) / vehicle.mass
        a_raw = vehicle.max_longitudinal_accel(v_prev, track.curvature[i - 1])
        a = accel_scale * (a_raw + drag_a) - drag_a
        v_try = np.sqrt(max(v_prev ** 2 + 2 * a * ds, 0.0))
        v_fwd[i] = max(min(v_try, v_corner[i]), V_MIN)

    v_bwd = v_corner.copy()
    for i in range(n - 2, -1, -1):
        v_next = v_bwd[i + 1]
        drag_a = vehicle.drag(v_next) / vehicle.mass
        d_raw = vehicle.max_longitudinal_decel(v_next, track.curvature[i + 1])
        d = brake_scale * (d_raw - drag_a) + drag_a
        v_try = np.sqrt(max(v_next ** 2 + 2 * d * ds, 0.0))
        v_bwd[i] = max(min(v_try, v_corner[i]), V_MIN)

    # Reaction time is folded into brake_scale by the Driver preset rather
    # than modeled in the integrator; modeling it as a brake-zone shift in
    # QSS is fragile and the empirical effect is well-approximated by a
    # constant brake-efficiency penalty.

    v = np.minimum(v_fwd, v_bwd)
    lap_time = float(np.sum(ds / np.maximum(v, 1e-3)))

    # Phase classification
    tol = 0.05
    phase = np.full(n, PHASE_ACCEL, dtype=np.int8)
    near_corner   = (v_corner < vehicle.v_max - tol) & (np.abs(v - v_corner) < tol)
    near_topspeed = np.abs(v - vehicle.v_max) < tol
    brake_winning = v_bwd < v_fwd - tol
    phase[brake_winning] = PHASE_BRAKE
    phase[near_topspeed] = PHASE_TOPSPEED
    phase[near_corner]   = PHASE_CORNER

    # Powertrain trace + per-tire wheel loads (Milestone 6)
    rpm      = np.zeros(n)
    gear     = np.zeros(n, dtype=np.int8)
    throttle = np.zeros(n)
    wheel_loads = np.zeros((n, 4))  # columns: FL, FR, RL, RR
    for i in range(n):
        wf, g, r = vehicle.drivetrain.select_gear(v[i], vehicle.engine)
        gear[i] = g
        rpm[i]  = r

        # actual a_long from the speed trace, a_lat from curvature
        if i + 1 < n:
            a_long = (v[i + 1] ** 2 - v[i] ** 2) / (2 * ds)
        else:
            a_long = 0.0
        a_lat = track.curvature[i] * v[i] ** 2
        wheel_loads[i] = vehicle.wheel_loads(v[i], a_long=a_long, a_lat=a_lat)

        if phase[i] == PHASE_BRAKE:
            throttle[i] = 0.0
        else:
            f_drive_needed = max(0.0, vehicle.mass * a_long + vehicle.drag(v[i]))
            throttle[i] = min(1.0, f_drive_needed / wf) if wf > 1e-6 else 0.0

    return {
        "speed": v, "lap_time": lap_time, "phase": phase,
        "rpm": rpm, "gear": gear, "throttle": throttle,
        "wheel_loads": wheel_loads,
    }


def _peak_power_kw(vehicle: Vehicle) -> float:
    return max(vehicle.engine.power) / 1000.0


def main() -> None:
    track = Track.from_csv(str(TRACK_CSV), name="Track", ds=1.0)
    # Auto-pick F1 spec when a real F1 reference lap is present, otherwise
    # fall back to the GT3 default.
    vehicle = f1_2024() if REF_CSV.exists() else Vehicle()
    sim = simulate(track, vehicle)
    speed       = sim["speed"]
    lap_time    = sim["lap_time"]
    phase       = sim["phase"]
    rpm         = sim["rpm"]
    gear        = sim["gear"]
    throttle    = sim["throttle"]
    wheel_loads = sim["wheel_loads"]

    print(f"Track   : {track.name}  ({track.length:.0f} m)")
    print(f"Vehicle : {vehicle.name}  ({vehicle.mass:.0f} kg, "
          f"~{_peak_power_kw(vehicle)*1.341:.0f} hp peak)")
    print(f"Lap time: {lap_time:.3f} s")
    print(f"Speed   : min {speed.min()*3.6:6.1f} | "
          f"avg {speed.mean()*3.6:6.1f} | max {speed.max()*3.6:6.1f}  km/h")
    n_shifts = int(np.sum(np.abs(np.diff(gear)) > 0))
    print(f"Gear    : {n_shifts} shifts | "
          f"peak rpm {rpm.max():.0f} | full-throttle {(throttle > 0.99).mean()*100:.1f}%")

    # Export the full per-meter sim trace for replay/analysis (Milestone 8)
    from telemetry import Telemetry
    sim_tele = Telemetry.from_sim(track, sim, vehicle, name="sim_lap")
    sim_tele.to_csv(ROOT / "data" / "sim_telemetry.csv")
    print(f"Saved   : data/sim_telemetry.csv ({len(sim_tele.time)} samples)")

    # Optional reference (FastF1) overlay
    ref_speed = None
    ref_label = "Reference"
    ref_xy = None
    real_brake_mask = None
    if REF_CSV.exists():
        ref = pd.read_csv(REF_CSV)
        ref_speed = np.interp(track.distance, ref["distance_m"], ref["speed_ms"])
        ref_label = "FastF1 reference"
        ref_xy = (
            np.interp(track.distance, ref["distance_m"], ref["x_m"]),
            np.interp(track.distance, ref["distance_m"], ref["y_m"]),
        )
        if "brake" in ref.columns:
            real_brake_mask = np.interp(
                track.distance, ref["distance_m"], ref["brake"].astype(float)
            ) > 0.5
        real_rpm = (
            np.interp(track.distance, ref["distance_m"], ref["rpm"])
            if "rpm" in ref.columns else None
        )
        real_throttle = (
            np.interp(track.distance, ref["distance_m"], ref["throttle"])
            if "throttle" in ref.columns else None
        )
        if "gear" in ref.columns:
            idx = np.searchsorted(ref["distance_m"], track.distance, side="left")
            idx = np.clip(idx, 0, len(ref) - 1)
            real_gear = ref["gear"].to_numpy()[idx]
        else:
            real_gear = None
    else:
        real_rpm = real_throttle = real_gear = None

    sim_brake_mask = (phase == PHASE_BRAKE)
    plot_speed_trace(
        distance=track.distance, speed_ms=speed, curvature=track.curvature,
        track_name=track.name, vehicle_name=vehicle.name, lap_time_s=lap_time,
        out_path=PLOTS / "speed_graph.png",
        reference_speed_ms=ref_speed, reference_label=ref_label,
        sim_brake_mask=sim_brake_mask, real_brake_mask=real_brake_mask,
    )
    print(f"Saved   : plots/speed_graph.png")

    if ref_xy is not None:
        plot_track_map(
            x=ref_xy[0], y=ref_xy[1], speed_ms=speed,
            title=f"{track.name} — sim speed on real layout",
            out_path=PLOTS / "track_map.png",
        )
        print(f"Saved   : plots/track_map.png")

    plot_gg_diagram(
        speed_ms=speed, curvature=track.curvature, distance=track.distance,
        title=f"{vehicle.name} G-G diagram",
        out_path=PLOTS / "gg_diagram.png",
    )
    print(f"Saved   : plots/gg_diagram.png")

    plot_accel_trace(
        distance=track.distance, speed_ms=speed, curvature=track.curvature,
        title=f"{vehicle.name} @ {track.name} — acceleration trace",
        out_path=PLOTS / "accel_trace.png",
    )
    print(f"Saved   : plots/accel_trace.png")

    plot_powertrain_trace(
        distance=track.distance,
        rpm=rpm, gear=gear, throttle=throttle,
        title=f"{vehicle.name} @ {track.name} — powertrain trace",
        out_path=PLOTS / "powertrain_trace.png",
        real_rpm=real_rpm, real_gear=real_gear, real_throttle=real_throttle,
        redline=vehicle.engine.rpm_redline,
    )
    print(f"Saved   : plots/powertrain_trace.png")

    # Tire diagnostics — sample loads spanning the lap's load range
    n_min = vehicle.mass * 9.81 / 4
    n_at_vmax = (vehicle.mass * 9.81 + vehicle.downforce(vehicle.v_max)) / 4
    sample_loads = np.linspace(n_min * 0.6, n_at_vmax * 1.1, 5)
    plot_tire_curves(
        tire=vehicle.tire, loads_n=list(sample_loads),
        title=f"{vehicle.name} — tire model (Pacejka)",
        out_path=PLOTS / "tire_curves.png",
    )
    print(f"Saved   : plots/tire_curves.png")

    # Combined-slip envelope with the lap's actual G-G operating points
    a_lat_g  = (track.curvature * speed ** 2) / 9.81
    dv_ds    = np.gradient(speed, track.distance)
    a_long_g = (speed * dv_ds) / 9.81
    n_typical = (vehicle.mass * 9.81 + vehicle.downforce(float(np.mean(speed)))) / 4
    plot_combined_slip(
        tire=vehicle.tire, fz_n=float(n_typical),
        title=f"{vehicle.name} — combined-slip envelope (F_z @ avg speed)",
        out_path=PLOTS / "combined_slip.png",
        operating_a_lat_g=a_lat_g, operating_a_long_g=a_long_g,
        operating_speed_kmh=speed * 3.6,
    )
    print(f"Saved   : plots/combined_slip.png")

    plot_combined_slip_coupling(
        tire=vehicle.tire, fz_n=float(n_typical),
        title=f"{vehicle.name} — combined-slip coupling",
        out_path=PLOTS / "combined_slip_coupling.png",
    )
    print(f"Saved   : plots/combined_slip_coupling.png")

    plot_tire_operating_window(
        tire=vehicle.tire, fz_n=float(n_typical),
        title=f"{vehicle.name} — tire operating window",
        out_path=PLOTS / "tire_window.png",
    )
    print(f"Saved   : plots/tire_window.png")

    # Milestone 6: per-tire load trace + snapshot diagram at hardest braking
    static_per_tire = vehicle.mass * 9.81 / 4.0
    plot_wheel_loads(
        distance=track.distance, wheel_loads=wheel_loads,
        static_load_per_tire=static_per_tire,
        title=f"{vehicle.name} @ {track.name} — wheel loads (4 corners)",
        out_path=PLOTS / "wheel_loads.png",
    )
    print(f"Saved   : plots/wheel_loads.png")

    # Snapshot at the meter with highest braking deceleration
    a_long_arr = np.gradient(speed, track.distance) * speed  # m/s^2
    a_lat_arr  = track.curvature * speed ** 2
    i_max_brake = int(np.argmin(a_long_arr))
    plot_weight_transfer_diagram(
        vehicle=vehicle,
        a_long_g=a_long_arr[i_max_brake] / 9.81,
        a_lat_g=a_lat_arr[i_max_brake] / 9.81,
        v_ms=float(speed[i_max_brake]),
        title=(f"Max braking event  (d={track.distance[i_max_brake]:.0f} m, "
               f"v={speed[i_max_brake]*3.6:.0f} km/h)"),
        out_path=PLOTS / "weight_transfer_brake.png",
    )
    print(f"Saved   : plots/weight_transfer_brake.png")

    # ---- Milestone 8: race-engineer dashboards ----
    plot_dashboard(
        tele=sim_tele,
        title=f"{vehicle.name} @ {track.name} — dashboard  ({lap_time:.3f} s)",
        out_path=PLOTS / "dashboard.png",
    )
    print(f"Saved   : plots/dashboard.png")

    if REF_CSV.exists():
        real_tele = Telemetry.from_reference_lap(REF_CSV, name="FastF1")
        plot_driver_comparison(
            sim_tele=sim_tele, real_tele=real_tele,
            title=f"{vehicle.name} vs FastF1 — driver comparison",
            out_path=PLOTS / "driver_comparison.png",
        )
        print(f"Saved   : plots/driver_comparison.png")
        plot_sector_analysis(
            sim_tele=sim_tele, real_tele=real_tele, n_sectors=3,
            title=f"Sim vs FastF1 — sector analysis  (Δ {sim_tele.lap_time_s - real_tele.lap_time_s:+.3f} s)",
            out_path=PLOTS / "sector_analysis.png",
        )
        print(f"Saved   : plots/sector_analysis.png")

    # ---- Milestone 9: driver-style comparison (4 profiles, same vehicle) ----
    runs = []
    for d, color in [(drv.OPTIMAL,  "#d62728"),
                     (drv.PRO,      "#ff7f0e"),
                     (drv.AMATEUR,  "#1f77b4"),
                     (drv.BEGINNER, "#7f7f7f")]:
        sim_d = simulate(track, vehicle, driver=d)
        runs.append((d.name, track.distance, sim_d["speed"],
                     sim_d["lap_time"], color))
    plot_driver_grid(
        driver_runs=runs,
        title=f"{vehicle.name} @ {track.name} — driver profile comparison",
        out_path=PLOTS / "driver_styles.png",
    )
    print(f"Saved   : plots/driver_styles.png")


if __name__ == "__main__":
    main()
