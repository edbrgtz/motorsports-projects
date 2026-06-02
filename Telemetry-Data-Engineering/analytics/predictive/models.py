"""Predictive models (Stage 5B).

Four scikit-learn-backed predictors, each with the same surface:

    .fit(df)         train on a feature-frame
    .predict(row)    return a typed Prediction object
    .save(path)
    .load(path)      classmethod

When too little data is available to train (≤ 2-3 complete laps), the
predictors fall back to a simple, deterministic rule that still beats
"no answer". The rule + the trained-model R² are surfaced through
the Prediction object so the dashboard can tell the user how
confident the platform is.

Persistence is joblib (sklearn's recommended path), but the fallback
also serialises — so a pickle of a freshly-built untrained predictor
is valid and usable.
"""

from __future__ import annotations
import logging
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Optional

import joblib
import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.metrics import r2_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .features import FEATURE_COLS

log = logging.getLogger(__name__)

MODELS_DIR_ENV = "TELEMETRY_MODELS_DIR"
DEFAULT_MODELS_DIR = Path("data/models")


# ---------- result types ----------

@dataclass
class Prediction:
    """One prediction emitted by any model."""
    value: float
    unit: str
    confidence: float           # 0..1
    method: str                 # "ridge" | "fallback" | "linfit" | …
    inputs: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


# ---------- numeric helpers ----------

def _safe(value: Any, default: float = 0.0) -> float:
    """Coerce to float, replacing None / NaN with `default`."""
    if value is None:
        return default
    try:
        v = float(value)
        if math.isnan(v):
            return default
        return v
    except (TypeError, ValueError):
        return default


def _row_array(row: pd.Series, cols: list[str]) -> np.ndarray:
    return np.asarray([_safe(row.get(c)) for c in cols], dtype=float).reshape(1, -1)


# =====================================================================
# 1. Lap-time predictor
# =====================================================================

class LapTimePredictor:
    """Predicts the *next* lap's time from current-lap features.

    Uses Ridge regression on FEATURE_COLS. Falls back to the previous
    lap-time + a tire-degradation-style slope when there isn't enough
    data to train.
    """

    def __init__(self) -> None:
        self.pipeline: Optional[Pipeline] = None
        self.feature_cols: list[str] = list(FEATURE_COLS)
        self.r2_train: float = 0.0
        self.n_train: int = 0

    def fit(self, df: pd.DataFrame) -> "LapTimePredictor":
        if df is None or df.empty or "next_lap_time" not in df.columns:
            self.pipeline = None
            self.n_train = 0
            return self
        X = df[self.feature_cols].fillna(0.0).to_numpy(dtype=float)
        y = df["next_lap_time"].to_numpy(dtype=float)
        if len(y) < 3:
            self.pipeline = None
            self.n_train = len(y)
            return self
        self.pipeline = Pipeline([
            ("scale", StandardScaler()),
            ("ridge", Ridge(alpha=1.0, random_state=0)),
        ])
        self.pipeline.fit(X, y)
        self.r2_train = float(r2_score(y, self.pipeline.predict(X)))
        self.n_train = int(len(y))
        return self

    def predict(self, row: pd.Series) -> Prediction:
        cur = _safe(row.get("lap_time"))
        if self.pipeline is None:
            # fallback: assume the same lap, plus a tiny degradation if
            # lap_time_delta_best > 0 (we're already off the pace).
            extra = max(0.0, _safe(row.get("lap_time_delta_best")) * 0.1)
            return Prediction(
                value=cur + extra,
                unit="s",
                confidence=0.30,
                method="fallback",
                notes="not enough complete laps to train",
            )
        X = _row_array(row, self.feature_cols)
        pred = float(self.pipeline.predict(X)[0])
        return Prediction(
            value=pred, unit="s",
            confidence=max(0.0, min(1.0, self.r2_train)),
            method="ridge",
            inputs={"current_lap_time": cur, "n_train": self.n_train,
                    "r2_train": round(self.r2_train, 3)},
        )

    def save(self, path: Path) -> None:
        joblib.dump(self.__dict__, str(path))

    @classmethod
    def load(cls, path: Path) -> "LapTimePredictor":
        obj = cls()
        obj.__dict__.update(joblib.load(str(path)))
        return obj


# =====================================================================
# 2. Tire-life predictor
# =====================================================================

class TireLifePredictor:
    """Estimates **laps of usable life left in the tire**.

    Trained on the lap-time drop-off slope (s/lap) seen so far + the
    max-tire-temp drift. Predicts laps until the lap-time has degraded
    by `cliff_threshold_s` (default 1.5 s) over the session best.
    """

    cliff_threshold_s = 1.5

    def __init__(self) -> None:
        self.slope_s_per_lap: float = 0.0
        self.intercept: float = 0.0
        self.n_train: int = 0
        self.r2_train: float = 0.0
        self.best_lap_time: float = 0.0

    def fit(self, df: pd.DataFrame) -> "TireLifePredictor":
        if df is None or df.empty:
            return self
        xs = df["lap"].to_numpy(dtype=float)
        ys = df["lap_time"].to_numpy(dtype=float)
        if len(xs) < 2:
            self.best_lap_time = float(np.min(ys)) if len(ys) else 0.0
            return self
        # least-squares slope + intercept
        mx, my = float(xs.mean()), float(ys.mean())
        sxx = float(((xs - mx) ** 2).sum())
        sxy = float(((xs - mx) * (ys - my)).sum())
        if sxx > 0:
            self.slope_s_per_lap = sxy / sxx
            self.intercept = my - self.slope_s_per_lap * mx
            ss_res = float(((ys - (self.slope_s_per_lap * xs + self.intercept))
                            ** 2).sum())
            ss_tot = float(((ys - my) ** 2).sum()) or 1.0
            self.r2_train = max(0.0, 1.0 - ss_res / ss_tot)
        self.best_lap_time = float(np.min(ys))
        self.n_train = int(len(ys))
        return self

    def predict(self, row: pd.Series) -> Prediction:
        cur = _safe(row.get("lap_time"))
        slope = self.slope_s_per_lap
        # If we don't have a useful slope yet, give a coarse estimate
        # based on how far over the best lap the driver currently is.
        if slope <= 1e-4 or self.n_train < 3:
            gap = max(0.0, cur - (self.best_lap_time or cur))
            laps_left = max(1.0, self.cliff_threshold_s - gap) * 30.0
            return Prediction(
                value=laps_left, unit="laps",
                confidence=0.20, method="fallback",
                notes=("flat session — model says tires are fresh; "
                        "showing a coarse heuristic estimate"),
            )
        already_lost = max(0.0, cur - self.best_lap_time)
        remaining_budget = max(0.0, self.cliff_threshold_s - already_lost)
        laps_left = remaining_budget / slope
        return Prediction(
            value=max(0.0, laps_left), unit="laps",
            confidence=max(0.0, min(1.0, self.r2_train)),
            method="linfit",
            inputs={
                "slope_s_per_lap": round(slope, 4),
                "best_lap_time": round(self.best_lap_time, 3),
                "current_lap_time": round(cur, 3),
                "cliff_threshold_s": self.cliff_threshold_s,
            },
        )

    def save(self, path: Path) -> None:
        joblib.dump(self.__dict__, str(path))

    @classmethod
    def load(cls, path: Path) -> "TireLifePredictor":
        obj = cls()
        obj.__dict__.update(joblib.load(str(path)))
        return obj


# =====================================================================
# 3. Battery depletion predictor
# =====================================================================

class BatteryDepletionPredictor:
    """How many more laps before SoC hits `soc_min` (default 0.05).

    Fits a linear SoC-vs-lap line; uses the slope to forward-project.
    """

    soc_min = 0.05

    def __init__(self) -> None:
        self.slope: float = 0.0          # ΔSoC per lap (typically negative)
        self.intercept: float = 0.0
        self.n_train: int = 0
        self.r2_train: float = 0.0

    def fit(self, df: pd.DataFrame) -> "BatteryDepletionPredictor":
        if df is None or df.empty:
            return self
        sub = df.dropna(subset=["avg_battery_soc"])
        if len(sub) < 2:
            return self
        xs = sub["lap"].to_numpy(dtype=float)
        ys = sub["avg_battery_soc"].to_numpy(dtype=float)
        mx, my = float(xs.mean()), float(ys.mean())
        sxx = float(((xs - mx) ** 2).sum())
        sxy = float(((xs - mx) * (ys - my)).sum())
        if sxx > 0:
            self.slope = sxy / sxx
            self.intercept = my - self.slope * mx
            ss_res = float(((ys - (self.slope * xs + self.intercept)) ** 2).sum())
            ss_tot = float(((ys - my) ** 2).sum()) or 1.0
            self.r2_train = max(0.0, 1.0 - ss_res / ss_tot)
        self.n_train = int(len(ys))
        return self

    def predict(self, row: pd.Series) -> Prediction:
        soc = _safe(row.get("avg_battery_soc"), default=1.0)
        cur_lap = _safe(row.get("lap"), default=1.0)
        if self.slope >= -1e-6 or self.n_train < 2:
            laps_left = float("inf") if soc > self.soc_min else 0.0
            return Prediction(
                value=laps_left if laps_left != float("inf") else 9999.0,
                unit="laps",
                confidence=0.20, method="fallback",
                notes=("no measurable depletion trend — showing best-case"),
                inputs={"current_soc": round(soc, 3)},
            )
        # Linear model: soc(lap) = slope * lap + intercept
        # Solve soc(lap) = soc_min for lap.
        lap_at_min = (self.soc_min - self.intercept) / self.slope
        laps_left = max(0.0, lap_at_min - cur_lap)
        return Prediction(
            value=laps_left, unit="laps",
            confidence=max(0.0, min(1.0, self.r2_train)),
            method="linfit",
            inputs={
                "slope_per_lap": round(self.slope, 5),
                "current_soc": round(soc, 3),
                "soc_min": self.soc_min,
            },
        )

    def save(self, path: Path) -> None:
        joblib.dump(self.__dict__, str(path))

    @classmethod
    def load(cls, path: Path) -> "BatteryDepletionPredictor":
        obj = cls()
        obj.__dict__.update(joblib.load(str(path)))
        return obj


# =====================================================================
# 4. Overheating predictor
# =====================================================================

class OverheatingPredictor:
    """Predicts the next lap's **peak tire temperature**.

    Same Ridge backbone as the lap-time predictor (different target).
    The dashboard shows a risk pill based on a configurable threshold.
    """

    risk_threshold_c = 110.0

    def __init__(self) -> None:
        self.pipeline: Optional[Pipeline] = None
        self.feature_cols: list[str] = list(FEATURE_COLS)
        self.r2_train: float = 0.0
        self.n_train: int = 0

    def fit(self, df: pd.DataFrame) -> "OverheatingPredictor":
        if df is None or df.empty or "next_max_tire_temp" not in df.columns:
            return self
        sub = df.dropna(subset=["next_max_tire_temp", "max_tire_temp"])
        if len(sub) < 3:
            self.pipeline = None
            self.n_train = len(sub)
            return self
        X = sub[self.feature_cols].fillna(0.0).to_numpy(dtype=float)
        y = sub["next_max_tire_temp"].to_numpy(dtype=float)
        self.pipeline = Pipeline([
            ("scale", StandardScaler()),
            ("ridge", Ridge(alpha=1.0, random_state=0)),
        ])
        self.pipeline.fit(X, y)
        self.r2_train = float(r2_score(y, self.pipeline.predict(X)))
        self.n_train = int(len(y))
        return self

    def predict(self, row: pd.Series) -> Prediction:
        cur_temp = _safe(row.get("max_tire_temp"))
        if self.pipeline is None:
            # fallback: assume small upward drift
            pred_temp = cur_temp + 1.0
            risk = "high" if pred_temp > self.risk_threshold_c else "low"
            return Prediction(
                value=pred_temp, unit="degC",
                confidence=0.30, method="fallback",
                notes="not enough laps with tire data",
                inputs={"risk": risk,
                        "risk_threshold_c": self.risk_threshold_c},
            )
        X = _row_array(row, self.feature_cols)
        pred_temp = float(self.pipeline.predict(X)[0])
        risk = "high" if pred_temp > self.risk_threshold_c else "low"
        return Prediction(
            value=pred_temp, unit="degC",
            confidence=max(0.0, min(1.0, self.r2_train)),
            method="ridge",
            inputs={
                "current_max_tire_temp": cur_temp,
                "risk": risk,
                "risk_threshold_c": self.risk_threshold_c,
                "n_train": self.n_train,
                "r2_train": round(self.r2_train, 3),
            },
        )

    def save(self, path: Path) -> None:
        joblib.dump(self.__dict__, str(path))

    @classmethod
    def load(cls, path: Path) -> "OverheatingPredictor":
        obj = cls()
        obj.__dict__.update(joblib.load(str(path)))
        return obj


# =====================================================================
# Bundled ensemble + persistence helpers
# =====================================================================

@dataclass
class PredictorBundle:
    """Convenience holder so the REST layer trains/loads four models at once."""
    lap_time: LapTimePredictor
    tire_life: TireLifePredictor
    battery: BatteryDepletionPredictor
    overheating: OverheatingPredictor

    @classmethod
    def empty(cls) -> "PredictorBundle":
        return cls(
            lap_time=LapTimePredictor(),
            tire_life=TireLifePredictor(),
            battery=BatteryDepletionPredictor(),
            overheating=OverheatingPredictor(),
        )

    def fit(self, df: pd.DataFrame) -> "PredictorBundle":
        self.lap_time.fit(df)
        self.tire_life.fit(df)
        self.battery.fit(df)
        self.overheating.fit(df)
        return self

    def save(self, dir_: Path) -> None:
        dir_.mkdir(parents=True, exist_ok=True)
        self.lap_time.save(dir_ / "lap_time.joblib")
        self.tire_life.save(dir_ / "tire_life.joblib")
        self.battery.save(dir_ / "battery.joblib")
        self.overheating.save(dir_ / "overheating.joblib")

    @classmethod
    def load(cls, dir_: Path) -> "PredictorBundle":
        return cls(
            lap_time=LapTimePredictor.load(dir_ / "lap_time.joblib"),
            tire_life=TireLifePredictor.load(dir_ / "tire_life.joblib"),
            battery=BatteryDepletionPredictor.load(dir_ / "battery.joblib"),
            overheating=OverheatingPredictor.load(dir_ / "overheating.joblib"),
        )


def models_dir(env: Optional[dict[str, str]] = None) -> Path:
    """Models dir, honouring `$TELEMETRY_MODELS_DIR`."""
    import os
    env = env if env is not None else os.environ
    return Path(env.get(MODELS_DIR_ENV, DEFAULT_MODELS_DIR))
