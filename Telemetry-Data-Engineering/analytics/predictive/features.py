"""Feature engineering (Stage 5B).

Build per-lap feature frames the predictors can consume.

The Stage-3 lap analyser already produces every per-lap scalar we
need (lap_time, max_speed_kmh, full_throttle_pct, max_tire_temp, …).
This module exists to:

  1. surface those features as a single named-column DataFrame
  2. derive a small set of *useful* extras the analyser doesn't
     compute (e.g. lap-time delta to best, cumulative energy estimate,
     ambient temperature default)
  3. shape the windows the predictors actually train on:
     `features_X(lap_n)` predicts `target_y(lap_n+1)` — so the
     dataset has one row per (lap_n, lap_n+1) pair.

Inputs:
  - `laps`: list[LapSummary]   (from analytics.lap_analysis.lap_summary)
  - `ambient_temp_c`: float    (configurable; defaults to 20 °C)

Output: pandas.DataFrame with FEATURE_COLS + TARGET_COLS.
"""

from __future__ import annotations
from dataclasses import dataclass
from typing import Iterable, Optional

import math
import pandas as pd

from analytics.lap_analysis.lap_summary import LapSummary

DEFAULT_AMBIENT_TEMP_C = 20.0

# Columns the predictors will see at inference time.
FEATURE_COLS: tuple[str, ...] = (
    "lap",
    "lap_time",                # current lap's time, baseline feature
    "avg_speed_kmh",
    "max_speed_kmh",
    "full_throttle_pct",
    "braking_pct",
    "max_rpm",
    "avg_throttle",
    "avg_brake",
    "max_tire_temp",
    "avg_battery_soc",
    "ambient_temp_c",
    "lap_time_delta_best",     # current lap time − session best (so far)
    "battery_used",            # 1 - avg_battery_soc
    "energy_proxy",            # rough kWh-style integral
)

# Targets we may train against (target table is a superset; per-model
# code picks the column it cares about).
TARGET_COLS: tuple[str, ...] = (
    "next_lap_time",
    "next_max_tire_temp",
    "next_avg_battery_soc",
)


@dataclass
class FeatureConfig:
    ambient_temp_c: float = DEFAULT_AMBIENT_TEMP_C
    # Cap energy_proxy contribution from a single lap so a 60 km/h pit
    # in/out lap doesn't dominate the regression.
    energy_clip_kWh: float = 50.0


def _energy_proxy(lap: LapSummary) -> float:
    """A toy kWh estimate: ∝ avg_speed² × lap_time × throttle.

    Not physically accurate — good enough for *relative* energy use
    and for training signals where laps trend monotonically."""
    v_ms = lap.avg_speed_kmh / 3.6
    # ½ m v² scaled — m=1500 kg, normalized to ~kWh range
    return (0.5 * 1500.0 * v_ms * v_ms * (lap.avg_throttle or 0.0)
            * lap.lap_time / 3.6e6)


def laps_to_feature_frame(laps: Iterable[LapSummary],
                           *, config: Optional[FeatureConfig] = None,
                           ) -> pd.DataFrame:
    """Build a per-lap feature DataFrame. One row per lap."""
    cfg = config or FeatureConfig()
    completes = [lp for lp in laps if lp.is_complete]
    if not completes:
        return pd.DataFrame(columns=list(FEATURE_COLS))

    rows: list[dict] = []
    running_best = math.inf
    for lp in completes:
        running_best = min(running_best, lp.lap_time)
        energy = min(_energy_proxy(lp), cfg.energy_clip_kWh)
        rows.append({
            "lap": lp.lap,
            "lap_time": lp.lap_time,
            "avg_speed_kmh": lp.avg_speed_kmh,
            "max_speed_kmh": lp.max_speed_kmh,
            "full_throttle_pct": lp.full_throttle_pct,
            "braking_pct": lp.braking_pct,
            "max_rpm": lp.max_rpm,
            "avg_throttle": lp.avg_throttle,
            "avg_brake": lp.avg_brake,
            "max_tire_temp": lp.max_tire_temp,
            "avg_battery_soc": lp.avg_battery_soc,
            "ambient_temp_c": cfg.ambient_temp_c,
            "lap_time_delta_best": lp.lap_time - running_best,
            "battery_used": (
                1.0 - lp.avg_battery_soc if lp.avg_battery_soc is not None else None
            ),
            "energy_proxy": energy,
        })
    df = pd.DataFrame(rows, columns=list(FEATURE_COLS))
    return df


def build_training_set(laps: Iterable[LapSummary],
                        *, config: Optional[FeatureConfig] = None,
                        ) -> pd.DataFrame:
    """Build (X, y) — features from lap N, targets from lap N+1.

    Drops rows where the next lap is missing or incomplete.
    """
    f = laps_to_feature_frame(laps, config=config).reset_index(drop=True)
    if len(f) < 2:
        return pd.DataFrame(columns=list(FEATURE_COLS) + list(TARGET_COLS))
    f["next_lap_time"] = f["lap_time"].shift(-1)
    f["next_max_tire_temp"] = f["max_tire_temp"].shift(-1)
    f["next_avg_battery_soc"] = f["avg_battery_soc"].shift(-1)
    # Drop the last row (no successor) and any rows missing the targets
    f = f.dropna(subset=["next_lap_time"])
    return f.reset_index(drop=True)


def latest_feature_row(laps: Iterable[LapSummary],
                        *, config: Optional[FeatureConfig] = None,
                        ) -> Optional[pd.Series]:
    """The most recent lap's features — what we'd hand to `predict()`."""
    f = laps_to_feature_frame(laps, config=config)
    if f.empty:
        return None
    return f.iloc[-1]
