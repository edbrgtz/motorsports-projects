"""Telemetry packet schema (Stage 2).

The canonical wire format for a single sample of car telemetry.
Channels match what a real motorsport ECU emits: drivetrain state
(speed, rpm, gear), driver inputs (throttle, brake), positional info
(distance, x, y), accelerations, tire temperatures, and battery state.

Designed to be the single source of truth across the system:
  - generator emits these
  - WebSocket broadcasts them as JSON
  - REST API serves them
  - SQLite stores them
  - Grafana / dashboard reads them
"""

from __future__ import annotations
from pydantic import BaseModel, Field
from typing import Optional


class TelemetrySample(BaseModel):
    """One telemetry packet from one car at one instant."""

    # Identity / timing
    session_id: str = Field(default="live", description="Free-form session id")
    timestamp: float = Field(..., description="Seconds since lap/session start")

    # Drivetrain
    speed: float       = Field(..., description="m/s")
    rpm: float         = Field(..., description="engine RPM")
    gear: int          = Field(..., description="1..N, 0 = neutral")
    throttle: float    = Field(..., ge=0.0, le=1.0, description="0..1")
    brake: float       = Field(..., ge=0.0, le=1.0, description="0..1 (or 0/1)")

    # Position / kinematics
    distance: float    = Field(0.0,  description="m, cumulative lap distance")
    x: Optional[float] = Field(None, description="m, world X")
    y: Optional[float] = Field(None, description="m, world Y")
    lat_g: Optional[float]  = Field(None, description="lateral g")
    long_g: Optional[float] = Field(None, description="longitudinal g")

    # Tires (per corner: front-left, front-right, rear-left, rear-right)
    tire_temp_fl: Optional[float] = Field(None, description="°C")
    tire_temp_fr: Optional[float] = Field(None, description="°C")
    tire_temp_rl: Optional[float] = Field(None, description="°C")
    tire_temp_rr: Optional[float] = Field(None, description="°C")

    # Battery (hybrid / KERS / electric)
    battery_soc: Optional[float] = Field(None, ge=0.0, le=1.0,
                                          description="State of charge, 0..1")
    battery_temp: Optional[float] = Field(None, description="°C")

    # Lap timing
    lap: int = Field(0, description="Lap number, 0 = warmup")
    lap_time: Optional[float] = Field(None, description="Last completed lap, s")

    # Convenience: km/h projection
    @property
    def speed_kmh(self) -> float:
        return self.speed * 3.6


class SessionInfo(BaseModel):
    """Metadata for one driving session."""
    session_id: str
    name: str = ""
    track: str = ""
    vehicle: str = ""
    started_at: float = 0.0
    sample_count: int = 0
