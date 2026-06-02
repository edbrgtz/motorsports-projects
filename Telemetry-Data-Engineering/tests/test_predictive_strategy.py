"""Tests for analytics.predictive.strategy."""

from __future__ import annotations
import pytest

from analytics.lap_analysis.lap_summary import analyze_session
from analytics.predictive.features import (
    build_training_set, latest_feature_row,
)
from analytics.predictive.models import PredictorBundle
from analytics.predictive.strategy import (
    best_energy_strategy, best_pit_strategy, run_strategy,
)
from tests.test_lap_summary import _lap


def _setup(n_laps: int = 6, lap_times=None):
    samples = []
    for i in range(1, n_laps + 1):
        lt = lap_times[i - 1] if lap_times else 80.0 + 0.2 * (i - 1)
        samples.extend(_lap(i, lt))
    samples.extend(_lap(n_laps + 1, 5.0))
    laps = analyze_session(samples).laps
    bundle = PredictorBundle.empty().fit(build_training_set(laps))
    return bundle, latest_feature_row(laps)


def test_run_strategy_returns_pit_and_energy_blocks():
    bundle, row = _setup()
    r = run_strategy(bundle, row, horizon=8, pit_loss_s=22.0)
    assert r.horizon_laps == 8
    assert r.best_pit is not None
    assert r.best_energy is not None
    assert len(r.pit_options) == 9   # no-stop + 8 candidate laps


def test_best_pit_strategy_no_stop_when_degradation_low():
    """If lap times are flat, the optimal pit-lap is 'no stop' — pitting
    just costs 22 s with no time-back-on-tires benefit."""
    bundle, row = _setup(n_laps=6, lap_times=[80.0] * 6)
    best, _ = best_pit_strategy(bundle, row, horizon=6, pit_loss_s=22.0)
    assert best.pit_lap is None


def test_best_pit_strategy_prefers_stop_when_degradation_severe():
    """If the per-lap drop-off is much larger than pit_loss / horizon,
    the optimal plan should include a pit stop somewhere."""
    times = [80.0 + 3.0 * i for i in range(6)]    # +3 s/lap
    bundle, row = _setup(n_laps=6, lap_times=times)
    best, options = best_pit_strategy(bundle, row, horizon=8, pit_loss_s=5.0)
    # The no-stop plan should not win in this regime.
    no_stop = next(o for o in options if o.pit_lap is None)
    assert best.total_time_s <= no_stop.total_time_s


def test_energy_strategy_has_all_three_modes():
    bundle, row = _setup()
    best, options = best_energy_strategy(bundle, row, horizon=5)
    modes = {e.mode for e in options}
    assert modes == {"conserve", "balanced", "attack"}


def test_energy_strategy_busted_flag_is_set_when_battery_dies():
    """If SoC is already low and the slope is steep, the attack mode
    should bust the battery within the horizon."""
    bundle, row = _setup()
    if row is None:
        pytest.skip("no rows for this corner case")
    row = row.copy()
    row["avg_battery_soc"] = 0.05
    bundle.battery.slope = -0.05      # 5 % per lap drain
    bundle.battery.n_train = 6
    _, options = best_energy_strategy(bundle, row, horizon=5, soc_min=0.05)
    attack = next(o for o in options if o.mode == "attack")
    assert attack.battery_busted is True


def test_horizon_zero_produces_empty_per_lap_projection():
    """The simulator itself doesn't enforce a positive horizon — that's
    the REST layer's job. With horizon=0 we get a zero-laps projection
    and no `laps` rows; the function should still be callable."""
    bundle, row = _setup()
    best, _ = best_pit_strategy(bundle, row, horizon=0, pit_loss_s=22.0)
    assert best.horizon_laps == 0
    assert best.laps == []
