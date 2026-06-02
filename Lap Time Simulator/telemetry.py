"""Race-engineer telemetry layer (Milestone 8).

A `Telemetry` is the full per-meter trace of one lap, packaged in the
columns a race engineer expects: time, distance, speed, throttle, brake,
gear, rpm, lateral g, longitudinal g, plus optional 4-corner wheel loads
and X/Y position. Round-trippable to CSV so a sim run can be saved,
shared, or replayed without re-running the solver.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
import numpy as np
import pandas as pd


# Standard channel names that travel through CSV. Single source of truth so
# importers (MoTeC, FastF1) can map onto a known schema.
STANDARD_CHANNELS = [
    "time_s",
    "distance_m",
    "speed_ms",
    "throttle",       # 0.0 - 1.0
    "brake",          # 0/1
    "gear",
    "rpm",
    "lat_g",
    "long_g",
    # optional
    "x_m", "y_m",
    "fz_fl", "fz_fr", "fz_rl", "fz_rr",
]


@dataclass
class Telemetry:
    name: str = "lap"
    lap_time_s: float = 0.0
    vehicle_name: str = ""
    track_name: str = ""

    time:      np.ndarray = field(default_factory=lambda: np.zeros(0))
    distance:  np.ndarray = field(default_factory=lambda: np.zeros(0))
    speed:     np.ndarray = field(default_factory=lambda: np.zeros(0))  # m/s
    throttle:  np.ndarray = field(default_factory=lambda: np.zeros(0))  # 0..1
    brake:     np.ndarray = field(default_factory=lambda: np.zeros(0))  # 0/1
    gear:      np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=int))
    rpm:       np.ndarray = field(default_factory=lambda: np.zeros(0))
    lat_g:     np.ndarray = field(default_factory=lambda: np.zeros(0))
    long_g:    np.ndarray = field(default_factory=lambda: np.zeros(0))

    # Optional / extension channels
    x:         np.ndarray | None = None
    y:         np.ndarray | None = None
    fz_fl:     np.ndarray | None = None
    fz_fr:     np.ndarray | None = None
    fz_rl:     np.ndarray | None = None
    fz_rr:     np.ndarray | None = None

    # ---------- factories ----------
    @classmethod
    def from_sim(cls, track, sim: dict, vehicle, name: str = "sim") -> "Telemetry":
        """Build telemetry from a simulate() result.

        sim must have keys: speed, lap_time, phase, rpm, gear, throttle.
        Optional: wheel_loads.
        """
        ds = float(track.distance[1] - track.distance[0])
        v = sim["speed"]
        time = np.concatenate(([0.0], np.cumsum(ds / np.maximum(v[:-1], 1e-3))))

        # G-forces — same derivation as the accel-trace plot
        a_lat  = track.curvature * v * v        # m/s^2
        dv_ds  = np.gradient(v, track.distance)
        a_long = v * dv_ds                      # m/s^2

        brake = (sim["phase"] == 1).astype(int)  # PHASE_BRAKE = 1

        tel = cls(
            name=name,
            lap_time_s=float(sim["lap_time"]),
            vehicle_name=getattr(vehicle, "name", ""),
            track_name=getattr(track, "name", ""),
            time=time,
            distance=track.distance.copy(),
            speed=v.copy(),
            throttle=sim["throttle"].copy(),
            brake=brake,
            gear=sim["gear"].copy().astype(int),
            rpm=sim["rpm"].copy(),
            lat_g=a_lat / 9.81,
            long_g=a_long / 9.81,
        )

        if "wheel_loads" in sim:
            wl = sim["wheel_loads"]
            tel.fz_fl = wl[:, 0].copy()
            tel.fz_fr = wl[:, 1].copy()
            tel.fz_rl = wl[:, 2].copy()
            tel.fz_rr = wl[:, 3].copy()
        return tel

    @classmethod
    def from_reference_lap(cls, ref_csv: str | Path,
                           name: str = "FastF1") -> "Telemetry":
        """Build telemetry from data/reference_lap.csv (FastF1 dump)."""
        df = pd.read_csv(ref_csv)
        v = df["speed_ms"].to_numpy()
        d = df["distance_m"].to_numpy()
        # Real telemetry doesn't have curvature in the same form; derive lat_g
        # from a finite-difference heading rate of the X/Y line.
        x = df["x_m"].to_numpy()
        y = df["y_m"].to_numpy()
        dx = np.gradient(x, d)
        dy = np.gradient(y, d)
        heading = np.unwrap(np.arctan2(dy, dx))
        kappa = np.gradient(heading, d)
        lat_g = kappa * v * v / 9.81
        long_g = (v * np.gradient(v, d)) / 9.81

        # Time from speed integration (matches FastF1 lap time within ~0.1%)
        ds = np.diff(d, prepend=d[0])
        time = np.cumsum(ds / np.maximum(v, 1e-3))
        time -= time[0]

        return cls(
            name=name,
            lap_time_s=float(time[-1]),
            track_name="",
            vehicle_name="real_telemetry",
            time=time, distance=d, speed=v,
            throttle=df.get("throttle", pd.Series(np.zeros_like(v))).to_numpy(),
            brake=df.get("brake", pd.Series(np.zeros_like(v))).to_numpy().astype(int),
            gear=df.get("gear",  pd.Series(np.zeros_like(v, dtype=int))).to_numpy().astype(int),
            rpm=df.get("rpm",    pd.Series(np.zeros_like(v))).to_numpy(),
            lat_g=lat_g, long_g=long_g,
            x=x, y=y,
        )

    # ---------- CSV round-trip ----------
    def to_csv(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        cols: dict[str, np.ndarray] = {
            "time_s":      self.time,
            "distance_m":  self.distance,
            "speed_ms":    self.speed,
            "throttle":    self.throttle,
            "brake":       self.brake,
            "gear":        self.gear,
            "rpm":         self.rpm,
            "lat_g":       self.lat_g,
            "long_g":      self.long_g,
        }
        for nm, arr in [("x_m", self.x), ("y_m", self.y),
                        ("fz_fl", self.fz_fl), ("fz_fr", self.fz_fr),
                        ("fz_rl", self.fz_rl), ("fz_rr", self.fz_rr)]:
            if arr is not None:
                cols[nm] = arr
        df = pd.DataFrame(cols)
        # Embed metadata as comments at the top of the file
        with open(path, "w") as f:
            f.write(f"# name={self.name}\n")
            f.write(f"# lap_time_s={self.lap_time_s}\n")
            f.write(f"# vehicle={self.vehicle_name}\n")
            f.write(f"# track={self.track_name}\n")
            df.to_csv(f, index=False)

    @classmethod
    def from_csv(cls, path: str | Path) -> "Telemetry":
        path = Path(path)
        meta: dict[str, str] = {}
        with open(path) as f:
            for line in f:
                if not line.startswith("#"):
                    break
                key, _, val = line[1:].strip().partition("=")
                meta[key.strip()] = val.strip()
        df = pd.read_csv(path, comment="#")
        return cls(
            name=meta.get("name", path.stem),
            lap_time_s=float(meta.get("lap_time_s", df["time_s"].iloc[-1])),
            vehicle_name=meta.get("vehicle", ""),
            track_name=meta.get("track", ""),
            time=df["time_s"].to_numpy(),
            distance=df["distance_m"].to_numpy(),
            speed=df["speed_ms"].to_numpy(),
            throttle=df["throttle"].to_numpy(),
            brake=df["brake"].to_numpy().astype(int),
            gear=df["gear"].to_numpy().astype(int),
            rpm=df["rpm"].to_numpy(),
            lat_g=df["lat_g"].to_numpy(),
            long_g=df["long_g"].to_numpy(),
            x=df["x_m"].to_numpy() if "x_m" in df else None,
            y=df["y_m"].to_numpy() if "y_m" in df else None,
            fz_fl=df["fz_fl"].to_numpy() if "fz_fl" in df else None,
            fz_fr=df["fz_fr"].to_numpy() if "fz_fr" in df else None,
            fz_rl=df["fz_rl"].to_numpy() if "fz_rl" in df else None,
            fz_rr=df["fz_rr"].to_numpy() if "fz_rr" in df else None,
        )

    # ---------- sector analysis ----------
    def sector_times(self, n_sectors: int = 3) -> list[float]:
        """Return time spent in each of n equal-length sectors.

        Uses interpolation at the exact sector boundaries so the sum of
        sector times equals the total lap time to machine precision.
        """
        L = self.distance[-1]
        bounds = np.linspace(0, L, n_sectors + 1)
        boundary_times = np.interp(bounds, self.distance, self.time)
        return [float(boundary_times[i + 1] - boundary_times[i])
                for i in range(n_sectors)]

    def delta_time(self, other: "Telemetry") -> np.ndarray:
        """Per-meter (self - other) cumulative time gap, interpolated to self's
        distance grid. Positive = self is slower at that point."""
        other_t = np.interp(self.distance, other.distance, other.time)
        return self.time - other_t


# ---------- MoTeC import (basic skeleton) ----------

MOTEC_CHANNEL_MAP = {
    # Common MoTeC channel name variants -> our schema
    "Time":              "time_s",
    "Distance":          "distance_m",
    "Ground Speed":      "speed_ms",     # often km/h — caller must convert
    "Speed":             "speed_ms",
    "Throttle Pos":      "throttle",
    "Throttle":          "throttle",
    "Brake Pos":         "brake",
    "Brake":             "brake",
    "Gear":              "gear",
    "Engine RPM":        "rpm",
    "RPM":               "rpm",
    "G Force Lat":       "lat_g",
    "G Force Long":      "long_g",
}


def import_motec_csv(path: str | Path, name: str = "motec",
                     speed_units: str = "kmh") -> Telemetry:
    """Read a MoTeC-style CSV and produce a Telemetry.

    MoTeC files typically have a multi-line header (metadata, channel names,
    units, then data). This implementation assumes the standard 'header end
    marker followed by channel-name row' layout. Adapt for your specific
    export profile if needed.

    speed_units: 'kmh' or 'ms' — MoTeC defaults to km/h.
    """
    path = Path(path)
    with open(path) as f:
        lines = f.readlines()
    # Find the channel-names row (first row that looks like it has numeric data after it)
    header_row = None
    for i, line in enumerate(lines):
        parts = line.strip().split(",")
        if len(parts) > 3 and parts[0].strip("\"' ").lower() in (
            "time", "distance", "gnd speed", "ground speed",
        ):
            header_row = i
            break
    if header_row is None:
        raise ValueError(f"{path}: couldn't find a MoTeC channel-names row")

    df = pd.read_csv(path, skiprows=header_row, header=0)
    df.columns = [c.strip("\"' ") for c in df.columns]
    # Map columns onto standard schema
    rename = {col: MOTEC_CHANNEL_MAP[col] for col in df.columns
              if col in MOTEC_CHANNEL_MAP}
    df = df.rename(columns=rename)

    if "speed_ms" in df and speed_units == "kmh":
        df["speed_ms"] = df["speed_ms"] / 3.6

    # Fill missing channels with zeros so the Telemetry is well-formed
    n = len(df)
    def col(name, default=0.0):
        return df[name].to_numpy() if name in df else np.full(n, default)

    return Telemetry(
        name=name,
        lap_time_s=float(col("time_s")[-1]) if "time_s" in df else 0.0,
        time=col("time_s"),
        distance=col("distance_m"),
        speed=col("speed_ms"),
        throttle=col("throttle") / (100.0 if (col("throttle").max() > 1.5) else 1.0),
        brake=(col("brake") > 0.5).astype(int),
        gear=col("gear").astype(int),
        rpm=col("rpm"),
        lat_g=col("lat_g"),
        long_g=col("long_g"),
    )
