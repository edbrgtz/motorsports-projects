"""Track geometry loader and resampler.

A track is a sequence of (distance, curvature) samples. Curvature kappa = 1/R
(units 1/m); zero on straights, positive in corners. Sign is ignored — a left
and a right of equal radius behave identically for lap time.

CSV format:
    distance_m, curvature_1pm
    0.0,       0.0
    50.0,      0.0
    80.0,      0.025      # ~40 m radius corner
    ...
"""

from dataclasses import dataclass
import numpy as np
import pandas as pd


@dataclass
class Track:
    name: str
    distance: np.ndarray   # cumulative distance, m, monotonically increasing
    curvature: np.ndarray  # 1/m, same length as distance

    @property
    def length(self) -> float:
        return float(self.distance[-1])

    @classmethod
    def from_csv(cls, path: str, name: str | None = None, ds: float = 1.0) -> "Track":
        """Load a track CSV and resample onto a uniform grid of step `ds` meters."""
        df = pd.read_csv(path)
        df.columns = [c.strip().lower() for c in df.columns]
        if "distance_m" not in df or "curvature_1pm" not in df:
            raise ValueError(
                "CSV must have columns: distance_m, curvature_1pm"
            )
        d_raw = df["distance_m"].to_numpy(dtype=float)
        k_raw = np.abs(df["curvature_1pm"].to_numpy(dtype=float))

        if not np.all(np.diff(d_raw) > 0):
            raise ValueError("distance_m must be strictly increasing")

        d_uniform = np.arange(0.0, d_raw[-1] + ds, ds)
        k_uniform = np.interp(d_uniform, d_raw, k_raw)
        return cls(
            name=name or path.rsplit("/", 1)[-1],
            distance=d_uniform,
            curvature=k_uniform,
        )
