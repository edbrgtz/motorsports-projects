"""Plotting helpers for lap simulation results."""

from pathlib import Path
import numpy as np
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection


def _ensure_dir(out_path: str | Path) -> Path:
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return out_path


def _zone_spans(mask: np.ndarray, distance: np.ndarray):
    """Yield (d_start, d_end) for each contiguous True run in mask."""
    in_zone = False
    start = 0
    for i, b in enumerate(mask):
        if b and not in_zone:
            start = i
            in_zone = True
        elif not b and in_zone:
            yield distance[start], distance[i - 1]
            in_zone = False
    if in_zone:
        yield distance[start], distance[-1]


def plot_speed_trace(
    distance: np.ndarray,
    speed_ms: np.ndarray,
    curvature: np.ndarray,
    track_name: str,
    vehicle_name: str,
    lap_time_s: float,
    out_path: str | Path,
    reference_speed_ms: np.ndarray | None = None,
    reference_label: str = "Reference",
    sim_brake_mask: np.ndarray | None = None,
    real_brake_mask: np.ndarray | None = None,
) -> None:
    """Speed (km/h) and curvature vs distance. Optional reference + brake overlays."""
    speed_kmh = speed_ms * 3.6

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(12, 6), sharex=True,
        gridspec_kw={"height_ratios": [3, 1]},
    )

    # Brake zone shading — drawn first so the lines render on top
    if sim_brake_mask is not None:
        first = True
        for d0, d1 in _zone_spans(sim_brake_mask, distance):
            ax1.axvspan(d0, d1, color="#d62728", alpha=0.18,
                        label="Sim braking" if first else None)
            first = False
    if real_brake_mask is not None:
        first = True
        for d0, d1 in _zone_spans(real_brake_mask, distance):
            ax1.axvspan(d0, d1, ymin=0.0, ymax=0.05,
                        color="#000000", alpha=0.7,
                        label="Real braking" if first else None)
            first = False

    ax1.plot(distance, speed_kmh, color="#d62728", linewidth=1.6, label="Simulated")
    if reference_speed_ms is not None:
        ax1.plot(distance, reference_speed_ms * 3.6, color="#333333",
                 linewidth=1.0, linestyle="--", label=reference_label)
    if (reference_speed_ms is not None or sim_brake_mask is not None
            or real_brake_mask is not None):
        ax1.legend(loc="lower right", fontsize=9)
    ax1.set_ylabel("Speed (km/h)")
    ax1.set_title(f"{vehicle_name} @ {track_name}   |   Lap time: {lap_time_s:.3f} s")
    ax1.grid(True, alpha=0.3)
    ax1.set_ylim(bottom=0)

    ax2.plot(distance, curvature, color="#1f77b4", linewidth=0.9)
    ax2.fill_between(distance, 0, curvature, color="#1f77b4", alpha=0.25)
    ax2.set_xlabel("Distance (m)")
    ax2.set_ylabel("Curvature (1/m)")
    ax2.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_track_map(
    x: np.ndarray,
    y: np.ndarray,
    speed_ms: np.ndarray,
    title: str,
    out_path: str | Path,
) -> None:
    """Track map with the racing line colored by speed (km/h)."""
    speed_kmh = speed_ms * 3.6
    points = np.array([x, y]).T.reshape(-1, 1, 2)
    segments = np.concatenate([points[:-1], points[1:]], axis=1)

    fig, ax = plt.subplots(figsize=(10, 10))
    lc = LineCollection(segments, cmap="plasma", linewidth=3.5)
    lc.set_array(speed_kmh[:-1])
    ax.add_collection(lc)
    ax.autoscale()
    ax.set_aspect("equal")
    ax.set_title(title)
    ax.set_xlabel("X (m)")
    ax.set_ylabel("Y (m)")
    ax.grid(True, alpha=0.3)
    cbar = fig.colorbar(lc, ax=ax, fraction=0.04, pad=0.02)
    cbar.set_label("Speed (km/h)")

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_accel_trace(
    distance: np.ndarray,
    speed_ms: np.ndarray,
    curvature: np.ndarray,
    title: str,
    out_path: str | Path,
) -> None:
    """Longitudinal and lateral acceleration (g) vs distance.

    a_long is derived via the chain rule from the simulated speed trace:
        a_long = v * dv/ds
    a_lat = kappa * v^2.
    """
    g = 9.81
    a_lat = curvature * speed_ms ** 2
    dv_ds = np.gradient(speed_ms, distance)
    a_long = speed_ms * dv_ds

    fig, (ax1, ax2) = plt.subplots(
        2, 1, figsize=(12, 6), sharex=True,
        gridspec_kw={"height_ratios": [1, 1]},
    )

    # Longitudinal: green when accelerating, red when braking
    ax1.plot(distance, a_long / g, color="black", linewidth=0.9)
    ax1.fill_between(distance, 0, a_long / g, where=(a_long >= 0),
                     color="#2ca02c", alpha=0.35, label="Accelerating")
    ax1.fill_between(distance, 0, a_long / g, where=(a_long < 0),
                     color="#d62728", alpha=0.35, label="Braking")
    ax1.axhline(0, color="k", linewidth=0.5)
    ax1.set_ylabel("Longitudinal g")
    ax1.set_title(title)
    ax1.legend(loc="lower right", fontsize=9)
    ax1.grid(True, alpha=0.3)

    ax2.plot(distance, a_lat / g, color="#1f77b4", linewidth=0.9)
    ax2.fill_between(distance, 0, a_lat / g, color="#1f77b4", alpha=0.30)
    ax2.set_xlabel("Distance (m)")
    ax2.set_ylabel("Lateral g")
    ax2.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_powertrain_trace(
    distance: np.ndarray,
    rpm: np.ndarray,
    gear: np.ndarray,
    throttle: np.ndarray,
    title: str,
    out_path: str | Path,
    real_rpm: np.ndarray | None = None,
    real_gear: np.ndarray | None = None,
    real_throttle: np.ndarray | None = None,
    redline: float | None = None,
) -> None:
    """Three stacked panels: RPM, gear (step), throttle %. Real telemetry
    overlay (dashed) when provided."""
    fig, (ax1, ax2, ax3) = plt.subplots(
        3, 1, figsize=(12, 7), sharex=True,
        gridspec_kw={"height_ratios": [2, 1, 1]},
    )

    ax1.plot(distance, rpm, color="#d62728", linewidth=1.4, label="Simulated")
    if real_rpm is not None:
        ax1.plot(distance, real_rpm, color="#333333", linewidth=1.0,
                 linestyle="--", label="FastF1")
        ax1.legend(loc="lower right", fontsize=9)
    if redline is not None:
        ax1.axhline(redline, color="#888888", linewidth=0.7, linestyle=":")
        ax1.text(distance[-1], redline, " redline", color="#666666",
                 va="center", fontsize=8)
    ax1.set_ylabel("RPM")
    ax1.set_title(title)
    ax1.grid(True, alpha=0.3)
    ax1.set_ylim(bottom=0)

    ax2.step(distance, gear, where="post", color="#1f77b4", linewidth=1.4,
             label="Simulated")
    if real_gear is not None:
        ax2.step(distance, real_gear, where="post", color="#333333",
                 linewidth=1.0, linestyle="--", label="FastF1")
        ax2.legend(loc="lower right", fontsize=9)
    ax2.set_ylabel("Gear")
    g_max = int(max(gear.max(), real_gear.max() if real_gear is not None else 0))
    ax2.set_yticks(range(0, g_max + 1))
    ax2.set_ylim(-0.5, g_max + 0.5)
    ax2.grid(True, alpha=0.3)

    ax3.plot(distance, throttle * 100, color="#2ca02c", linewidth=1.2,
             label="Simulated")
    ax3.fill_between(distance, 0, throttle * 100, color="#2ca02c", alpha=0.20)
    if real_throttle is not None:
        ax3.plot(distance, real_throttle * 100, color="#333333",
                 linewidth=1.0, linestyle="--", label="FastF1")
        ax3.legend(loc="lower right", fontsize=9)
    ax3.set_xlabel("Distance (m)")
    ax3.set_ylabel("Throttle (%)")
    ax3.set_ylim(-5, 105)
    ax3.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_gg_diagram(
    speed_ms: np.ndarray,
    curvature: np.ndarray,
    distance: np.ndarray,
    title: str,
    out_path: str | Path,
) -> None:
    """G-G diagram: longitudinal vs lateral acceleration in g.

    Lateral g comes directly from kappa * v^2.
    Longitudinal g is estimated from d(v)/dt (chain rule with ds/dt = v).
    """
    g = 9.81
    a_lat = curvature * speed_ms ** 2
    # a_long = v * dv/ds
    dv_ds = np.gradient(speed_ms, distance)
    a_long = speed_ms * dv_ds

    fig, ax = plt.subplots(figsize=(8, 8))
    sc = ax.scatter(a_lat / g, a_long / g, c=speed_ms * 3.6,
                    cmap="viridis", s=8, alpha=0.7)
    ax.axhline(0, color="k", linewidth=0.5)
    ax.axvline(0, color="k", linewidth=0.5)
    lim = max(2.5, np.nanmax(np.abs(np.r_[a_lat, a_long])) / g * 1.05)
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_aspect("equal")
    ax.set_xlabel("Lateral g")
    ax.set_ylabel("Longitudinal g  (+ accel / – brake)")
    ax.set_title(title)
    ax.grid(True, alpha=0.3)
    cbar = fig.colorbar(sc, ax=ax, fraction=0.04, pad=0.02)
    cbar.set_label("Speed (km/h)")

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_tire_curves(
    tire,
    loads_n: list[float],
    title: str,
    out_path: str | Path,
) -> None:
    """Pacejka tire diagnostics — two panels.

    Left:  F_y vs slip angle for each of the given vertical loads.
           Shows the classic peak + saturation shape and how it scales.
    Right: Effective peak mu vs vertical load — the 'load sensitivity' curve.
    """
    import math as _m
    alphas_deg = np.linspace(-15, 15, 301)
    alphas_rad = np.deg2rad(alphas_deg)

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

    colors = plt.cm.viridis(np.linspace(0.15, 0.85, len(loads_n)))
    for fz, c in zip(loads_n, colors):
        fy = np.array([tire.lateral_force(a, fz) for a in alphas_rad])
        ax1.plot(alphas_deg, fy / 1000.0, color=c, linewidth=1.4,
                 label=f"{fz/1000:.1f} kN")
        peak_alpha = tire.peak_slip_angle_rad(fz)
        peak_fy = tire.lateral_force(peak_alpha, fz)
        ax1.plot(_m.degrees(peak_alpha), peak_fy / 1000.0, "o", color=c,
                 markersize=6, markeredgecolor="white", markeredgewidth=0.8)

    ax1.axhline(0, color="k", linewidth=0.5)
    ax1.axvline(0, color="k", linewidth=0.5)
    ax1.set_xlabel("Slip angle (deg)")
    ax1.set_ylabel("Lateral force F_y (kN)")
    ax1.set_title("Magic Formula at varying vertical load")
    ax1.legend(loc="lower right", fontsize=8, title="F_z per tire")
    ax1.grid(True, alpha=0.3)

    fz_sweep = np.linspace(500, max(loads_n) * 1.4, 200)
    mu = np.array([tire.mu_at(fz) for fz in fz_sweep])
    ax2.plot(fz_sweep / 1000, mu, color="#d62728", linewidth=1.6)
    ax2.scatter([fz / 1000 for fz in loads_n],
                [tire.mu_at(fz) for fz in loads_n],
                c=colors, s=40, edgecolor="white", linewidth=0.8, zorder=3)
    ax2.axhline(tire.mu_peak, color="#888888", linestyle=":", linewidth=0.7)
    ax2.axvline(tire.n_ref / 1000, color="#888888", linestyle=":", linewidth=0.7)
    ax2.set_xlabel("Vertical load F_z per tire (kN)")
    ax2.set_ylabel("Peak mu")
    ax2.set_title("Load sensitivity — peak grip vs load")
    ax2.grid(True, alpha=0.3)
    ax2.set_ylim(bottom=0)

    fig.suptitle(title, y=1.02, fontsize=11)
    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_combined_slip(
    tire,
    fz_n: float,
    title: str,
    out_path: str | Path,
    operating_a_lat_g: np.ndarray | None = None,
    operating_a_long_g: np.ndarray | None = None,
    operating_speed_kmh: np.ndarray | None = None,
) -> None:
    """Friction-circle envelope at a given vertical load + optional lap
    operating points overlaid as a scatter."""
    mu_eff = tire.mu_at(fz_n)
    radius_g = mu_eff
    theta = np.linspace(0, 2 * np.pi, 360)

    fig, ax = plt.subplots(figsize=(8, 8))
    ax.plot(radius_g * np.cos(theta), radius_g * np.sin(theta),
            color="#d62728", linewidth=1.4,
            label=f"Tire envelope  (μ={mu_eff:.2f} at F_z={fz_n/1000:.1f} kN)")
    ax.fill(radius_g * np.cos(theta), radius_g * np.sin(theta),
            color="#d62728", alpha=0.06)

    if (operating_a_lat_g is not None and operating_a_long_g is not None):
        c = operating_speed_kmh if operating_speed_kmh is not None else None
        sc = ax.scatter(operating_a_lat_g, operating_a_long_g,
                        c=c, cmap="viridis", s=8, alpha=0.7,
                        label="Lap operating points")
        if c is not None:
            cbar = fig.colorbar(sc, ax=ax, fraction=0.04, pad=0.02)
            cbar.set_label("Speed (km/h)")

    ax.axhline(0, color="k", linewidth=0.5)
    ax.axvline(0, color="k", linewidth=0.5)
    lim = radius_g * 1.15
    ax.set_xlim(-lim, lim)
    ax.set_ylim(-lim, lim)
    ax.set_aspect("equal")
    ax.set_xlabel("Lateral g")
    ax.set_ylabel("Longitudinal g  (+ accel / – brake)")
    ax.set_title(title)
    ax.legend(loc="upper right", fontsize=9)
    ax.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_combined_slip_coupling(
    tire,
    fz_n: float,
    title: str,
    out_path: str | Path,
) -> None:
    """Show how lateral grip degrades when longitudinal slip is added.

    Two panels:
    - Left: F_y vs slip angle at several slip ratios (κ = 0, 0.05, 0.10, ...).
            Each line is what's left of cornering grip if you're also braking/
            accelerating at that slip ratio.
    - Right: peak combined force vector traced as you sweep slip ratio while
            holding peak lateral slip — the friction ellipse in force space.
    """
    import math as _m
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(13, 5))

    alphas_deg = np.linspace(-15, 15, 301)
    alphas_rad = np.deg2rad(alphas_deg)
    slip_ratios = [0.0, 0.05, 0.10, 0.15, 0.20]
    colors = plt.cm.plasma(np.linspace(0.15, 0.85, len(slip_ratios)))

    for k, c in zip(slip_ratios, colors):
        fy = np.array([tire.combined_force(a, k, fz_n)[1] for a in alphas_rad])
        ax1.plot(alphas_deg, fy / 1000.0, color=c, linewidth=1.4,
                 label=f"κ = {k:.2f}")

    ax1.axhline(0, color="k", linewidth=0.5)
    ax1.axvline(0, color="k", linewidth=0.5)
    ax1.set_xlabel("Slip angle (deg)")
    ax1.set_ylabel("Lateral force F_y (kN)")
    ax1.set_title("F_y vs α at increasing slip ratio κ")
    ax1.legend(loc="lower right", fontsize=9)
    ax1.grid(True, alpha=0.3)

    # Right panel: trace the F_x, F_y locus as slip vector rotates
    alpha_pk = tire.peak_slip_angle_rad(fz_n)
    kappa_pk = tire.peak_slip_ratio(fz_n)
    theta = np.linspace(0, 2 * _m.pi, 360)
    fx_pts, fy_pts = [], []
    for t in theta:
        a = alpha_pk * _m.sin(t)
        k = kappa_pk * _m.cos(t)
        fx, fy = tire.combined_force(a, k, fz_n)
        fx_pts.append(fx / 1000)
        fy_pts.append(fy / 1000)
    ax2.plot(fy_pts, fx_pts, color="#d62728", linewidth=1.4,
             label="Combined-slip locus at peak slip")
    fx_max = tire.mu_long_at(fz_n) * fz_n / 1000
    fy_max = tire.mu_at(fz_n)      * fz_n / 1000
    ellipse_t = np.linspace(0, 2 * _m.pi, 360)
    ax2.plot(fy_max * np.cos(ellipse_t), fx_max * np.sin(ellipse_t),
             color="#888888", linewidth=0.8, linestyle="--",
             label="Friction ellipse (pure-axis peaks)")
    ax2.axhline(0, color="k", linewidth=0.5)
    ax2.axvline(0, color="k", linewidth=0.5)
    ax2.set_xlabel("F_y (kN)")
    ax2.set_ylabel("F_x (kN)  (+ accel / – brake)")
    ax2.set_aspect("equal")
    ax2.set_title(f"Combined slip force locus  (F_z = {fz_n/1000:.1f} kN)")
    ax2.legend(loc="upper right", fontsize=9)
    ax2.grid(True, alpha=0.3)

    fig.suptitle(title, y=1.02, fontsize=11)
    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_tire_operating_window(
    tire,
    fz_n: float,
    title: str,
    out_path: str | Path,
) -> None:
    """2x2 panels showing mu vs pressure, temperature, camber, plus the
    current operating point on each curve. Helps you see the sensitivity
    band and how much grip you're sacrificing if any input is off."""
    fig, ((ax1, ax2), (ax3, ax4)) = plt.subplots(2, 2, figsize=(12, 9))

    # Pressure sweep
    p = np.linspace(max(80, tire.pressure_opt_kpa - 80),
                    tire.pressure_opt_kpa + 80, 200)
    mu_p = []
    for pi in p:
        t2 = _clone_tire_with(tire, pressure_kpa=float(pi))
        mu_p.append(t2.mu_at(fz_n))
    ax1.plot(p, mu_p, color="#1f77b4", linewidth=1.6)
    ax1.axvline(tire.pressure_opt_kpa, color="#888", linestyle=":", linewidth=0.8)
    ax1.scatter([tire.pressure_kpa], [tire.mu_at(fz_n)], color="#d62728",
                s=60, zorder=3, edgecolor="white", linewidth=0.8)
    ax1.set_xlabel("Pressure (kPa)")
    ax1.set_ylabel("Peak mu (lateral)")
    ax1.set_title("Pressure window")
    ax1.grid(True, alpha=0.3)

    # Temperature sweep
    T = np.linspace(tire.temperature_opt_c - 50, tire.temperature_opt_c + 50, 200)
    mu_T = []
    for Ti in T:
        t2 = _clone_tire_with(tire, temperature_c=float(Ti))
        mu_T.append(t2.mu_at(fz_n))
    ax2.plot(T, mu_T, color="#ff7f0e", linewidth=1.6)
    ax2.axvline(tire.temperature_opt_c, color="#888", linestyle=":", linewidth=0.8)
    ax2.scatter([tire.temperature_c], [tire.mu_at(fz_n)], color="#d62728",
                s=60, zorder=3, edgecolor="white", linewidth=0.8)
    ax2.set_xlabel("Carcass temperature (°C)")
    ax2.set_ylabel("Peak mu (lateral)")
    ax2.set_title("Temperature window")
    ax2.grid(True, alpha=0.3)

    # Camber sweep — lateral
    gamma = np.linspace(-6, 1, 200)
    mu_g_lat  = []
    mu_g_long = []
    for gi in gamma:
        t2 = _clone_tire_with(tire, camber_deg=float(gi))
        mu_g_lat.append(t2.mu_at(fz_n))
        mu_g_long.append(t2.mu_long_at(fz_n))
    ax3.plot(gamma, mu_g_lat,  color="#2ca02c", linewidth=1.6, label="Lateral")
    ax3.plot(gamma, mu_g_long, color="#9467bd", linewidth=1.6, label="Longitudinal")
    ax3.axvline(tire.camber_opt_deg, color="#888", linestyle=":", linewidth=0.8)
    ax3.scatter([tire.camber_deg], [tire.mu_at(fz_n)],     color="#d62728",
                s=60, zorder=3, edgecolor="white", linewidth=0.8)
    ax3.scatter([tire.camber_deg], [tire.mu_long_at(fz_n)], color="#d62728",
                s=60, zorder=3, edgecolor="white", linewidth=0.8)
    ax3.set_xlabel("Camber (deg)")
    ax3.set_ylabel("Peak mu")
    ax3.set_title("Camber window — lateral vs longitudinal trade")
    ax3.legend(loc="lower right", fontsize=9)
    ax3.grid(True, alpha=0.3)

    # Summary panel
    ax4.axis("off")
    summary = (
        f"Operating point at F_z = {fz_n/1000:.1f} kN\n\n"
        f"  Pressure    : {tire.pressure_kpa:.0f} kPa  "
        f"(opt {tire.pressure_opt_kpa:.0f})\n"
        f"  Temperature : {tire.temperature_c:.0f} °C   "
        f"(opt {tire.temperature_opt_c:.0f})\n"
        f"  Camber      : {tire.camber_deg:+.1f} °     "
        f"(opt {tire.camber_opt_deg:+.1f})\n\n"
        f"  μ_lat       : {tire.mu_at(fz_n):.3f}\n"
        f"  μ_long      : {tire.mu_long_at(fz_n):.3f}\n\n"
        f"  Operating factor: {tire._operating_factor():.3f}\n"
        f"  Camber factor (lat): {tire._camber_factor_lat():.3f}\n"
        f"  Camber factor (long): {tire._camber_factor_long():.3f}\n"
    )
    ax4.text(0.05, 0.95, summary, fontsize=11, family="monospace",
             va="top", ha="left", transform=ax4.transAxes)

    fig.suptitle(title, y=1.00, fontsize=12)
    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def _clone_tire_with(tire, **changes):
    """Shallow copy of a Tire with overridden fields — used for sweeps."""
    from dataclasses import replace
    return replace(tire, **changes)


def plot_wheel_loads(
    distance: np.ndarray,
    wheel_loads: np.ndarray,
    static_load_per_tire: float,
    title: str,
    out_path: str | Path,
) -> None:
    """Per-tire vertical loads vs distance — 4 lines for FL, FR, RL, RR.

    The static-load reference line shows what each tire would carry with no
    weight transfer. Distance above the line = tire is loaded up by transfer.
    """
    fl, fr, rl, rr = (wheel_loads[:, 0], wheel_loads[:, 1],
                      wheel_loads[:, 2], wheel_loads[:, 3])

    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(12, 7), sharex=True)

    # Front axle
    ax1.plot(distance, fl / 1000, color="#1f77b4", linewidth=1.2, label="Front Left  (inside)")
    ax1.plot(distance, fr / 1000, color="#d62728", linewidth=1.2, label="Front Right (outside)")
    ax1.axhline(static_load_per_tire / 1000, color="#888", linewidth=0.7,
                linestyle=":", label=f"Static ({static_load_per_tire/1000:.1f} kN)")
    ax1.set_ylabel("Front load (kN)")
    ax1.set_title(title)
    ax1.legend(loc="upper right", fontsize=8)
    ax1.grid(True, alpha=0.3)

    # Rear axle
    ax2.plot(distance, rl / 1000, color="#1f77b4", linewidth=1.2, label="Rear Left  (inside)")
    ax2.plot(distance, rr / 1000, color="#d62728", linewidth=1.2, label="Rear Right (outside)")
    ax2.axhline(static_load_per_tire / 1000, color="#888", linewidth=0.7,
                linestyle=":", label=f"Static ({static_load_per_tire/1000:.1f} kN)")
    ax2.set_ylabel("Rear load (kN)")
    ax2.set_xlabel("Distance (m)")
    ax2.legend(loc="upper right", fontsize=8)
    ax2.grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_weight_transfer_diagram(
    vehicle,
    a_long_g: float,
    a_lat_g: float,
    v_ms: float,
    title: str,
    out_path: str | Path,
) -> None:
    """Schematic top-down view of the car showing relative wheel loads at one
    instant. Tire color intensity = load. Useful for snapshotting a corner."""
    import math as _m
    fl, fr, rl, rr = vehicle.wheel_loads(v_ms, a_long_g * 9.81, a_lat_g * 9.81)
    loads = [fl, fr, rl, rr]
    labels = ["FL", "FR", "RL", "RR"]
    max_load = max(max(loads), 1.0)

    # Schematic car: wheelbase along Y, track width along X
    L = vehicle.wheelbase
    t = vehicle.track_width
    positions = {
        "FL": (-t / 2,  L / 2),
        "FR": ( t / 2,  L / 2),
        "RL": (-t / 2, -L / 2),
        "RR": ( t / 2, -L / 2),
    }

    fig, ax = plt.subplots(figsize=(7, 9))
    # Car body
    ax.add_patch(plt.Rectangle((-t / 2 - 0.1, -L / 2 - 0.2),
                                t + 0.2, L + 0.4,
                                fill=False, edgecolor="#333", linewidth=1))
    # Wheels — size proportional to load
    for lbl, (px, py), load in zip(labels, positions.values(), loads):
        radius = 0.06 + 0.10 * (load / max_load)
        color_intensity = load / max_load
        color = plt.cm.YlOrRd(0.3 + 0.7 * color_intensity)
        ax.add_patch(plt.Circle((px, py), radius, color=color, ec="black", lw=1))
        ax.text(px, py - radius - 0.10, f"{lbl}\n{load/1000:.2f} kN",
                ha="center", va="top", fontsize=10, family="monospace")

    # Arrows: a_long up/down on left side, a_lat right on top
    ax.annotate("", xy=(0, L/2 + 0.5), xytext=(0, L/2 + 0.1),
                arrowprops=dict(arrowstyle="->", lw=2,
                                color="#2ca02c" if a_long_g >= 0 else "#d62728"))
    ax.text(0.1, L/2 + 0.3, f"a_long = {a_long_g:+.2f} g", fontsize=10)
    if abs(a_lat_g) > 0.01:
        ax.annotate("", xy=(t/2 + 0.5, 0), xytext=(t/2 + 0.1, 0),
                    arrowprops=dict(arrowstyle="->", lw=2, color="#1f77b4"))
        ax.text(t/2 + 0.6, 0, f"a_lat = {a_lat_g:.2f} g", fontsize=10, va="center")

    ax.set_xlim(-t / 2 - 1.2, t / 2 + 1.5)
    ax.set_ylim(-L / 2 - 0.8, L / 2 + 1.0)
    ax.set_aspect("equal")
    ax.set_title(title)
    ax.set_xlabel("Track-width axis (m)")
    ax.set_ylabel("Wheelbase axis (m)")
    ax.grid(True, alpha=0.2)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_lines_on_track(
    lines: list,  # list of (line, speed_ms, label, color, linestyle)
    title: str,
    out_path: str | Path,
) -> None:
    """Overlay multiple candidate racing lines on the same track map.

    Each entry: (Line, speed_array, label, color, linestyle).
    The first entry is treated as the reference and drawn with a wider line
    for visual emphasis.
    """
    fig, ax = plt.subplots(figsize=(11, 11))
    for i, (line, _speed, label, color, ls) in enumerate(lines):
        lw = 2.0 if i == 0 else 1.6
        alpha = 0.55 if ls == ":" else 0.90
        ax.plot(line.x, line.y, color=color, linestyle=ls, linewidth=lw,
                alpha=alpha, label=label)

    ax.set_aspect("equal")
    ax.set_xlabel("X (m)")
    ax.set_ylabel("Y (m)")
    ax.set_title(title)
    ax.legend(loc="best", fontsize=9, framealpha=0.95)
    ax.grid(True, alpha=0.3)
    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_velocity_heatmap(
    line,
    speed_ms: np.ndarray,
    title: str,
    out_path: str | Path,
) -> None:
    """Track map of one line, colored by simulated speed — heat-map view."""
    # Speed has the simulator's grid length (ds=1 m). Line.x/y is at the
    # native sample resolution. Resample line onto the speed grid first.
    s_speed = np.arange(0.0, len(speed_ms), 1.0)
    s_line  = np.linspace(0.0, len(speed_ms) - 1, len(line.x))
    x = np.interp(s_speed, s_line, line.x)
    y = np.interp(s_speed, s_line, line.y)
    speed_kmh = speed_ms * 3.6

    points = np.array([x, y]).T.reshape(-1, 1, 2)
    segments = np.concatenate([points[:-1], points[1:]], axis=1)

    fig, ax = plt.subplots(figsize=(11, 11))
    lc = LineCollection(segments, cmap="plasma", linewidth=4.0)
    lc.set_array(speed_kmh[:-1])
    ax.add_collection(lc)
    ax.autoscale()
    ax.set_aspect("equal")
    ax.set_title(title)
    ax.set_xlabel("X (m)")
    ax.set_ylabel("Y (m)")
    ax.grid(True, alpha=0.3)
    cbar = fig.colorbar(lc, ax=ax, fraction=0.04, pad=0.02)
    cbar.set_label("Speed (km/h)")

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


# ---------- Milestone 8: race-engineer dashboards ----------

def plot_dashboard(tele, title: str, out_path) -> None:
    """6-panel race-engineer view of a single lap."""
    d = tele.distance
    fig, axs = plt.subplots(6, 1, figsize=(13, 12), sharex=True,
                            gridspec_kw={"height_ratios":
                                         [3, 1.5, 1.2, 1.5, 1.5, 1.5]})
    fig.suptitle(title, fontsize=13, y=0.995)

    axs[0].plot(d, tele.speed * 3.6, color="#d62728", linewidth=1.4)
    axs[0].fill_between(d, 0, tele.speed * 3.6, color="#d62728", alpha=0.08)
    axs[0].set_ylabel("Speed (km/h)"); axs[0].grid(True, alpha=0.3)
    axs[0].set_ylim(bottom=0)

    axs[1].fill_between(d, 0,  tele.throttle * 100, color="#2ca02c",
                        alpha=0.5, label="Throttle %")
    axs[1].fill_between(d, 0, -tele.brake * 100, color="#d62728",
                        alpha=0.5, label="Brake on")
    axs[1].axhline(0, color="k", linewidth=0.5)
    axs[1].set_ylabel("Pedal"); axs[1].set_ylim(-105, 105)
    axs[1].legend(loc="upper right", fontsize=8); axs[1].grid(True, alpha=0.3)

    axs[2].step(d, tele.gear, where="post", color="#1f77b4", linewidth=1.2)
    g_max = int(max(tele.gear.max(), 1))
    axs[2].set_yticks(range(0, g_max + 1))
    axs[2].set_ylim(-0.5, g_max + 0.5)
    axs[2].set_ylabel("Gear"); axs[2].grid(True, alpha=0.3)

    axs[3].plot(d, tele.rpm, color="#ff7f0e", linewidth=1.0)
    axs[3].set_ylabel("RPM"); axs[3].grid(True, alpha=0.3)
    axs[3].set_ylim(bottom=0)

    axs[4].plot(d, tele.lat_g, color="#1f77b4", linewidth=1.0)
    axs[4].fill_between(d, 0, tele.lat_g, color="#1f77b4", alpha=0.25)
    axs[4].set_ylabel("Lateral g"); axs[4].grid(True, alpha=0.3)

    axs[5].plot(d, tele.long_g, color="black", linewidth=0.9)
    axs[5].fill_between(d, 0, tele.long_g, where=(tele.long_g >= 0),
                        color="#2ca02c", alpha=0.35)
    axs[5].fill_between(d, 0, tele.long_g, where=(tele.long_g < 0),
                        color="#d62728", alpha=0.35)
    axs[5].axhline(0, color="k", linewidth=0.5)
    axs[5].set_ylabel("Long g"); axs[5].set_xlabel("Distance (m)")
    axs[5].grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_driver_comparison(sim_tele, real_tele, title: str, out_path) -> None:
    """5-channel sim-vs-real overlay aligned by distance."""
    d = sim_tele.distance
    real_speed    = np.interp(d, real_tele.distance, real_tele.speed) * 3.6
    real_throttle = np.interp(d, real_tele.distance, real_tele.throttle) * 100
    real_brake = (np.interp(d, real_tele.distance,
                            real_tele.brake.astype(float)) > 0.5).astype(int)
    real_gear = np.interp(d, real_tele.distance, real_tele.gear).round().astype(int)
    real_rpm  = np.interp(d, real_tele.distance, real_tele.rpm)

    fig, axs = plt.subplots(5, 1, figsize=(13, 11), sharex=True,
                            gridspec_kw={"height_ratios": [3, 1.5, 1, 1.5, 1.5]})
    fig.suptitle(title, fontsize=13, y=0.995)

    axs[0].plot(d, sim_tele.speed * 3.6, color="#d62728", linewidth=1.4,
                label=f"Sim ({sim_tele.lap_time_s:.3f} s)")
    axs[0].plot(d, real_speed, color="#333333", linewidth=1.0, linestyle="--",
                label=f"Real ({real_tele.lap_time_s:.3f} s)")
    axs[0].set_ylabel("Speed (km/h)")
    axs[0].legend(loc="lower right", fontsize=9)
    axs[0].grid(True, alpha=0.3); axs[0].set_ylim(bottom=0)

    axs[1].plot(d, sim_tele.throttle * 100, color="#2ca02c", linewidth=1.0,
                label="Sim throttle")
    axs[1].plot(d, real_throttle, color="#333333", linewidth=1.0, linestyle="--",
                label="Real throttle")
    axs[1].set_ylabel("Throttle %"); axs[1].set_ylim(-5, 105)
    axs[1].legend(loc="lower right", fontsize=8); axs[1].grid(True, alpha=0.3)

    axs[2].fill_between(d, 0, sim_tele.brake, color="#d62728", alpha=0.4,
                        label="Sim brake")
    axs[2].fill_between(d, 0, -real_brake, color="#000000", alpha=0.4,
                        label="Real brake")
    axs[2].axhline(0, color="k", linewidth=0.5)
    axs[2].set_ylabel("Brake"); axs[2].set_ylim(-1.2, 1.2)
    axs[2].set_yticks([-1, 0, 1])
    axs[2].legend(loc="upper right", fontsize=8); axs[2].grid(True, alpha=0.3)

    axs[3].step(d, sim_tele.gear, where="post", color="#1f77b4", linewidth=1.2,
                label="Sim gear")
    axs[3].step(d, real_gear, where="post", color="#333333", linewidth=1.0,
                linestyle="--", label="Real gear")
    g_max = int(max(sim_tele.gear.max(), real_gear.max()))
    axs[3].set_yticks(range(0, g_max + 1))
    axs[3].set_ylim(-0.5, g_max + 0.5)
    axs[3].set_ylabel("Gear")
    axs[3].legend(loc="lower right", fontsize=8); axs[3].grid(True, alpha=0.3)

    axs[4].plot(d, sim_tele.rpm, color="#ff7f0e", linewidth=1.0, label="Sim RPM")
    axs[4].plot(d, real_rpm, color="#333333", linewidth=1.0, linestyle="--",
                label="Real RPM")
    axs[4].set_ylabel("RPM"); axs[4].set_xlabel("Distance (m)")
    axs[4].legend(loc="lower right", fontsize=8); axs[4].grid(True, alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_sector_analysis(sim_tele, real_tele, n_sectors: int,
                          title: str, out_path) -> None:
    """Delta-time trace + per-sector breakdown bars."""
    d = sim_tele.distance
    real_t_on_d = np.interp(d, real_tele.distance, real_tele.time)
    delta = sim_tele.time - real_t_on_d

    sim_sectors  = sim_tele.sector_times(n_sectors)
    real_sectors = real_tele.sector_times(n_sectors)

    fig = plt.figure(figsize=(13, 7))
    gs = fig.add_gridspec(2, 1, height_ratios=[2, 1])
    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1])

    ax1.plot(d, delta, color="#d62728", linewidth=1.4)
    ax1.fill_between(d, 0, delta, where=(delta >= 0), color="#d62728",
                     alpha=0.25, label="Sim slower")
    ax1.fill_between(d, 0, delta, where=(delta < 0),  color="#2ca02c",
                     alpha=0.25, label="Sim faster")
    ax1.axhline(0, color="k", linewidth=0.7)
    L = d[-1]
    for i in range(1, n_sectors):
        ax1.axvline(L * i / n_sectors, color="#888",
                    linewidth=0.7, linestyle=":")
    ax1.set_ylabel("Δ time (s)  (sim − real)")
    ax1.set_xlabel("Distance (m)")
    ax1.set_title(title)
    ax1.legend(loc="lower right", fontsize=9)
    ax1.grid(True, alpha=0.3)

    x = np.arange(n_sectors)
    width = 0.35
    ax2.bar(x - width / 2, sim_sectors,  width, color="#d62728",
            label=f"Sim ({sum(sim_sectors):.3f} s)")
    ax2.bar(x + width / 2, real_sectors, width, color="#333333",
            label=f"Real ({sum(real_sectors):.3f} s)")
    for i, (s, r) in enumerate(zip(sim_sectors, real_sectors)):
        ax2.text(i, max(s, r) + 0.3, f"Δ {s - r:+.3f} s",
                 ha="center", fontsize=9)
    ax2.set_xticks(x)
    ax2.set_xticklabels([f"S{i+1}" for i in range(n_sectors)])
    ax2.set_ylabel("Sector time (s)")
    ax2.legend(loc="lower right", fontsize=9)
    ax2.grid(True, axis="y", alpha=0.3)

    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


# ---------- Milestone 9: driver model visualizations ----------

def plot_lap_distribution(laps, baseline: float, driver_name: str,
                           title: str, out_path) -> None:
    """Histogram + key statistics for a Monte Carlo lap-time run."""
    fig, ax = plt.subplots(figsize=(11, 5))
    n_bins = max(15, min(40, len(laps) // 5))
    ax.hist(laps, bins=n_bins, color="#1f77b4", alpha=0.65, edgecolor="white")
    ax.axvline(baseline, color="#888", linestyle="--", linewidth=1,
               label=f"Baseline (no jitter) {baseline:.3f} s")
    ax.axvline(laps.mean(), color="#d62728", linewidth=1.4,
               label=f"Mean {laps.mean():.3f} s")
    ax.axvline(laps.min(),  color="#2ca02c", linewidth=1.0,
               linestyle=":", label=f"Best {laps.min():.3f} s")
    ax.set_xlabel("Lap time (s)")
    ax.set_ylabel("Count")
    ax.set_title(title)
    ax.legend(loc="upper right", fontsize=9)
    ax.grid(True, axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)


def plot_driver_grid(driver_runs, title: str, out_path) -> None:
    """Overlay multiple driver speed traces.

    driver_runs: list of (driver_name, distance, speed_ms, lap_time_s, color).
    """
    fig, ax = plt.subplots(figsize=(13, 6))
    for name, d, v, t, color in driver_runs:
        ax.plot(d, v * 3.6, color=color, linewidth=1.3,
                label=f"{name}  ({t:.3f} s)")
    ax.set_xlabel("Distance (m)")
    ax.set_ylabel("Speed (km/h)")
    ax.set_title(title)
    ax.legend(loc="lower right", fontsize=9)
    ax.grid(True, alpha=0.3)
    ax.set_ylim(bottom=0)
    fig.tight_layout()
    fig.savefig(_ensure_dir(out_path), dpi=140)
    plt.close(fig)
