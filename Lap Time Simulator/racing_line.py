"""Racing-line construction and parameterization.

A `Line` is a closed (or open) 2D path expressed as (distance, x, y, curvature).
The QSS solver only needs |curvature|, but we keep X/Y so we can:
  - offset the line perpendicular to its tangent (for line variations),
  - visualize the line on a track map.

Conventions:
- distance = cumulative arc length, monotonically increasing, meters.
- offsets in offset_line are signed: positive = left of travel direction.
"""

from __future__ import annotations
from dataclasses import dataclass
import math
from pathlib import Path
import numpy as np


def _smooth(x: np.ndarray, window: int = 21, polyorder: int = 3) -> np.ndarray:
    try:
        from scipy.signal import savgol_filter
        if window % 2 == 0:
            window += 1
        window = min(window, len(x) - (1 - len(x) % 2))
        if window < polyorder + 2:
            return x
        return savgol_filter(x, window, polyorder)
    except ImportError:
        kernel = np.ones(window) / window
        return np.convolve(x, kernel, mode="same")


def _curvature_from_xy(x: np.ndarray, y: np.ndarray):
    """Return (distance_m, signed_curvature_1pm)."""
    dx = np.diff(x)
    dy = np.diff(y)
    ds = np.hypot(dx, dy)
    s = np.concatenate(([0.0], np.cumsum(ds)))

    heading = np.unwrap(np.arctan2(dy, dx))
    s_mid = 0.5 * (s[:-1] + s[1:])
    dtheta = np.diff(heading)
    ds_mid = np.diff(s_mid)
    ds_mid = np.where(ds_mid == 0, 1e-6, ds_mid)
    kappa_mid = dtheta / ds_mid

    # interpolate back onto sample grid + smooth. We smooth |kappa| (not the
    # signed version) so this matches fastf1_loader.py exactly — any
    # downstream sim run against either source produces the same lap time.
    s_for_interp = np.concatenate(([s_mid[0]],
                                   0.5 * (s_mid[:-1] + s_mid[1:]),
                                   [s_mid[-1]]))
    k_for_interp = np.concatenate(([kappa_mid[0]], kappa_mid, [kappa_mid[-1]]))
    kappa = np.interp(s, s_for_interp, k_for_interp)
    kappa = _smooth(np.abs(kappa), window=21, polyorder=3)
    return s, kappa


@dataclass
class Line:
    name: str
    distance: np.ndarray
    x: np.ndarray
    y: np.ndarray
    curvature: np.ndarray  # signed

    @property
    def length(self) -> float:
        return float(self.distance[-1])

    @classmethod
    def from_xy(cls, x: np.ndarray, y: np.ndarray, name: str = "line") -> "Line":
        # Drop near-duplicate points (zero-length segments cause NaN gradients
        # downstream — common in real telemetry sampled in time, not distance).
        dx = np.diff(x)
        dy = np.diff(y)
        seg = np.hypot(dx, dy)
        keep = np.concatenate(([True], seg > 1e-4))
        x = np.asarray(x)[keep]
        y = np.asarray(y)[keep]
        s, kappa = _curvature_from_xy(x, y)
        return cls(name=name, distance=s, x=x.copy(), y=y.copy(), curvature=kappa)


def offset_line(ref: Line, offsets: np.ndarray, name: str = "offset") -> Line:
    """Return a new Line by displacing each point of `ref` by `offsets[i]`
    perpendicular to the ref's tangent (positive = left)."""
    if len(offsets) != len(ref.distance):
        raise ValueError("offsets must have same length as ref.distance")

    dx = np.gradient(ref.x, ref.distance)
    dy = np.gradient(ref.y, ref.distance)
    norm = np.hypot(dx, dy)
    norm = np.where(norm == 0, 1e-9, norm)
    # Unit tangent
    tx, ty = dx / norm, dy / norm
    # Left-normal (rotate tangent +90°)
    nx, ny = -ty, tx

    x_new = ref.x + offsets * nx
    y_new = ref.y + offsets * ny
    return Line.from_xy(x_new, y_new, name=name)


def offsets_from_control_points(
    ref_length: float, n_samples: int,
    control_offsets: np.ndarray,
) -> np.ndarray:
    """Spline-interpolate `control_offsets` (length M) onto a length-N grid.

    The control points are spaced evenly along the lap. The boundary values
    are clamped to be equal (start == finish) so the line is closed.
    """
    M = len(control_offsets)
    s_ref = np.linspace(0, ref_length, n_samples)
    s_ctrl = np.linspace(0, ref_length, M)
    try:
        from scipy.interpolate import PchipInterpolator
        # Force closure: average endpoint values
        ctrl_closed = control_offsets.copy()
        avg = 0.5 * (ctrl_closed[0] + ctrl_closed[-1])
        ctrl_closed[0] = ctrl_closed[-1] = avg
        interp = PchipInterpolator(s_ctrl, ctrl_closed, extrapolate=True)
        return interp(s_ref)
    except ImportError:
        return np.interp(s_ref, s_ctrl, control_offsets)


def evaluate_line(line: Line, vehicle, simulate_fn, ds: float = 1.0):
    """Run the lap simulator on a candidate line. Returns the sim result dict
    plus the line itself for convenience.

    `simulate_fn(track, vehicle)` should be the simulator entry point — passed
    in to avoid a circular import with main.py.
    """
    from track import Track
    # Resample onto uniform grid of step ds
    d_uniform = np.arange(0.0, line.length + ds, ds)
    k_uniform = np.interp(d_uniform, line.distance, np.abs(line.curvature))
    track = Track(name=line.name, distance=d_uniform, curvature=k_uniform)
    sim = simulate_fn(track, vehicle)
    return sim, track
