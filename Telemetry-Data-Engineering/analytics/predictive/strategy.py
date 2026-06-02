"""Strategy simulation (Stage 5B).

Given the trained predictors + the current lap's features, simulate
several candidate strategies forward `horizon` laps and rank them.

Two questions a race engineer asks every stint:

  1. **Pit-stop timing** — pitting costs `pit_loss_s` (the time lost
     in the pit lane vs a green-flag lap, default 22 s). After the
     stop, tires reset to fresh: future lap-time degradation
     restarts from zero. We sweep candidate pit laps from "no stop"
     through every lap in the horizon, and pick the one with the
     lowest total time.

  2. **Energy strategy** — three modes:
       conserve  — drop avg_throttle / max_speed by 8 %
       balanced  — use the current pace
       attack    — lift everything by 6 %
     We score each mode on (a) total time + (b) whether battery would
     deplete past `soc_min` inside the horizon. The cheapest mode that
     doesn't bust the battery wins.

The simulator is deterministic given the predictors. That's the
point: every dashboard refresh shows the same recommendation until
new lap data arrives.
"""

from __future__ import annotations
import copy
from dataclasses import asdict, dataclass, field
from typing import Optional

import pandas as pd

from .features import latest_feature_row
from .models import PredictorBundle


# ---------- result types ----------

@dataclass
class PitStrategy:
    pit_lap: Optional[int]              # None == "no stop"
    horizon_laps: int
    total_time_s: float
    laps: list[dict] = field(default_factory=list)


@dataclass
class EnergyStrategy:
    mode: str
    horizon_laps: int
    total_time_s: float
    final_soc: float
    battery_busted: bool
    laps: list[dict] = field(default_factory=list)


@dataclass
class StrategyResult:
    horizon_laps: int
    pit_loss_s: float
    best_pit: PitStrategy
    pit_options: list[PitStrategy]
    best_energy: EnergyStrategy
    energy_options: list[EnergyStrategy]

    def as_dict(self) -> dict:
        return {
            "horizon_laps": self.horizon_laps,
            "pit_loss_s": self.pit_loss_s,
            "best_pit": asdict(self.best_pit),
            "pit_options": [asdict(p) for p in self.pit_options],
            "best_energy": asdict(self.best_energy),
            "energy_options": [asdict(e) for e in self.energy_options],
        }


# ---------- core ----------

def _mutate_row(row: pd.Series, deltas: dict[str, float]) -> pd.Series:
    out = row.copy()
    for k, v in deltas.items():
        if k in out.index:
            out[k] = (out[k] or 0.0) + v
        else:
            out[k] = v
    return out


def _reset_for_pit(row: pd.Series) -> pd.Series:
    """Tires + battery effects of a pit stop on the next-lap feature row."""
    out = row.copy()
    if "max_tire_temp" in out.index:
        out["max_tire_temp"] = 70.0          # fresh tires start cool
    out["lap_time_delta_best"] = 0.0
    return out


def _project_pit_strategy(bundle: PredictorBundle,
                           start_row: pd.Series,
                           pit_lap: Optional[int],
                           horizon: int,
                           pit_loss_s: float) -> PitStrategy:
    row = start_row.copy()
    cur_lap = int(row.get("lap", 0))
    total = 0.0
    laps_out: list[dict] = []
    for step in range(1, horizon + 1):
        next_lap_num = cur_lap + step
        pitting = pit_lap is not None and next_lap_num == pit_lap
        # Predict next lap time from the current row.
        pred = bundle.lap_time.predict(row)
        lap_time = float(pred.value)
        if pitting:
            lap_time += pit_loss_s
        total += lap_time
        # Roll the row forward.
        new_row = row.copy()
        new_row["lap"] = next_lap_num
        new_row["lap_time"] = pred.value           # rolled, no pit cost
        if pitting:
            new_row = _reset_for_pit(new_row)
        laps_out.append({
            "lap": next_lap_num,
            "lap_time_s": round(lap_time, 3),
            "pit": pitting,
            "method": pred.method,
        })
        row = new_row
    return PitStrategy(
        pit_lap=pit_lap, horizon_laps=horizon,
        total_time_s=round(total, 3), laps=laps_out,
    )


def best_pit_strategy(bundle: PredictorBundle,
                       feature_row: pd.Series,
                       *, horizon: int = 10,
                       pit_loss_s: float = 22.0,
                       ) -> tuple[PitStrategy, list[PitStrategy]]:
    """Try "no stop" + each candidate lap; return (best, all_ranked)."""
    candidates: list[PitStrategy] = []
    candidates.append(_project_pit_strategy(
        bundle, feature_row, None, horizon, pit_loss_s,
    ))
    cur_lap = int(feature_row.get("lap", 0))
    for k in range(1, horizon + 1):
        pit_lap = cur_lap + k
        candidates.append(_project_pit_strategy(
            bundle, feature_row, pit_lap, horizon, pit_loss_s,
        ))
    ranked = sorted(candidates, key=lambda p: p.total_time_s)
    return ranked[0], ranked


# ---------- energy strategy ----------

ENERGY_MODES: dict[str, dict[str, float]] = {
    "conserve": {
        "avg_throttle": -0.08, "max_speed_kmh": -0.05 * 300.0,
    },
    "balanced": {},
    "attack": {
        "avg_throttle": 0.04, "max_speed_kmh": 0.03 * 300.0,
    },
}


def _project_energy_strategy(bundle: PredictorBundle,
                              start_row: pd.Series,
                              mode: str,
                              horizon: int,
                              soc_min: float) -> EnergyStrategy:
    row = _mutate_row(start_row, ENERGY_MODES.get(mode, {}))
    cur_soc = float(row.get("avg_battery_soc") or 1.0)
    total = 0.0
    laps_out: list[dict] = []
    busted = False
    for step in range(1, horizon + 1):
        pred_lt = bundle.lap_time.predict(row)
        # Apply mode adjustment to the predicted lap time too.
        if mode == "conserve":
            pred_lt_val = pred_lt.value * 1.015
        elif mode == "attack":
            pred_lt_val = pred_lt.value * 0.995
        else:
            pred_lt_val = pred_lt.value
        total += pred_lt_val

        # SoC step from the battery predictor's slope
        # (slope is per-lap, baked into the trained model — we lean on
        # it rather than re-running predict() per step).
        soc_step = bundle.battery.slope if bundle.battery.n_train >= 2 else -0.01
        if mode == "conserve":
            soc_step *= 0.6
        elif mode == "attack":
            soc_step *= 1.25
        cur_soc = max(0.0, cur_soc + soc_step)
        if cur_soc < soc_min and not busted:
            busted = True
        laps_out.append({
            "lap": int(row.get("lap", 0)) + step,
            "lap_time_s": round(pred_lt_val, 3),
            "predicted_soc": round(cur_soc, 4),
        })
        row = row.copy()
        row["lap"] = (row.get("lap") or 0) + 1
        row["lap_time"] = pred_lt_val
        row["avg_battery_soc"] = cur_soc
    return EnergyStrategy(
        mode=mode, horizon_laps=horizon,
        total_time_s=round(total, 3),
        final_soc=round(cur_soc, 4),
        battery_busted=busted,
        laps=laps_out,
    )


def best_energy_strategy(bundle: PredictorBundle,
                          feature_row: pd.Series,
                          *, horizon: int = 10,
                          soc_min: float = 0.05,
                          ) -> tuple[EnergyStrategy, list[EnergyStrategy]]:
    options = [
        _project_energy_strategy(bundle, feature_row, mode, horizon, soc_min)
        for mode in ENERGY_MODES.keys()
    ]
    # Penalise battery-busted plans heavily.
    options_sorted = sorted(
        options,
        key=lambda e: (e.battery_busted, e.total_time_s),
    )
    return options_sorted[0], options


# ---------- top-level ----------

def run_strategy(bundle: PredictorBundle,
                  feature_row: pd.Series,
                  *, horizon: int = 10,
                  pit_loss_s: float = 22.0,
                  soc_min: float = 0.05,
                  ) -> StrategyResult:
    best_p, options_p = best_pit_strategy(
        bundle, feature_row, horizon=horizon, pit_loss_s=pit_loss_s,
    )
    best_e, options_e = best_energy_strategy(
        bundle, feature_row, horizon=horizon, soc_min=soc_min,
    )
    return StrategyResult(
        horizon_laps=horizon, pit_loss_s=pit_loss_s,
        best_pit=best_p, pit_options=options_p,
        best_energy=best_e, energy_options=options_e,
    )


def strategy_from_laps(bundle: PredictorBundle, laps,
                        **kwargs) -> Optional[StrategyResult]:
    """Convenience: build features from laps + run the strategy."""
    row = latest_feature_row(laps)
    if row is None:
        return None
    return run_strategy(bundle, row, **kwargs)
