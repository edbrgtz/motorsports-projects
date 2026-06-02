"""Driver model (Milestone 9).

A `Driver` adapts the perfect-AI QSS solver into something that resembles
a real human. The simulator still computes the physical envelope; the
driver layer says how much of that envelope the human can actually use.

Four knobs, each in [0, 1] (1.0 = perfectly optimal):
  - brake_efficiency:     fraction of available brake force used
  - throttle_aggression:  fraction of available accel used out of corners
  - cornering_aggression: fraction of available cornering speed taken
  - reaction_time_s:      delay before brake application (pushes brake point
                          later; the car arrives at the corner too fast)

Plus `consistency_sigma` — used by the Monte Carlo runner to perturb each
parameter draw-by-draw and produce a lap-time distribution that mirrors
real driver variability.
"""

from __future__ import annotations
from dataclasses import dataclass, replace
import numpy as np


@dataclass(frozen=True)
class Driver:
    name: str = "Optimal AI"
    brake_efficiency:     float = 1.00
    throttle_aggression:  float = 1.00
    cornering_aggression: float = 1.00
    reaction_time_s:      float = 0.00
    consistency_sigma:    float = 0.00  # std-dev applied to all four knobs

    def perturbed(self, rng: np.random.Generator) -> "Driver":
        """Return a new Driver with each knob jittered by N(0, consistency_sigma)
        and clipped to [0, 1.05]. Used inside the Monte Carlo loop."""
        if self.consistency_sigma <= 0:
            return self
        def jitter(v: float) -> float:
            return float(np.clip(v + rng.normal(0, self.consistency_sigma), 0.1, 1.05))
        # reaction time also wobbles, ±50% of its sigma scale
        rt = max(0.0, self.reaction_time_s
                 + rng.normal(0, self.consistency_sigma * 0.5))
        return replace(
            self,
            brake_efficiency=jitter(self.brake_efficiency),
            throttle_aggression=jitter(self.throttle_aggression),
            cornering_aggression=jitter(self.cornering_aggression),
            reaction_time_s=rt,
        )


# ---------- presets ----------
# Calibrated so that running the f1_2024 preset on Monza with each driver
# produces a plausible lap-time spread relative to VER's 79.886 s.

OPTIMAL    = Driver(name="Optimal AI",
                    brake_efficiency=1.00, throttle_aggression=1.00,
                    cornering_aggression=1.00, reaction_time_s=0.00,
                    consistency_sigma=0.00)

PRO        = Driver(name="F1 Pro",
                    brake_efficiency=0.97, throttle_aggression=0.95,
                    cornering_aggression=0.98, reaction_time_s=0.18,
                    consistency_sigma=0.01)

AMATEUR    = Driver(name="Quick Amateur",
                    brake_efficiency=0.85, throttle_aggression=0.85,
                    cornering_aggression=0.90, reaction_time_s=0.30,
                    consistency_sigma=0.03)

BEGINNER   = Driver(name="Beginner",
                    brake_efficiency=0.65, throttle_aggression=0.70,
                    cornering_aggression=0.75, reaction_time_s=0.45,
                    consistency_sigma=0.06)

PRESETS = {p.name: p for p in (OPTIMAL, PRO, AMATEUR, BEGINNER)}
