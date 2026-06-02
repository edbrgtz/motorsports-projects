"""Cleaning stage (Stage 4).

Take a list of TelemetrySample (or a DataFrame straight off a CSV) and:

  1. drop rows with bad / corrupted required fields
     (NaN where the schema says NOT NULL — speed, rpm, gear, throttle, brake)
  2. de-duplicate by `timestamp` within a session — keep the last write
  3. forward-fill *short* gaps in optional channels (≤ `max_gap` samples)
  4. clip driver inputs and SoC into their physically valid ranges
  5. drop rows that still violate hard physical bounds after clipping
  6. sort by timestamp ascending

Returns the cleaned list of TelemetrySample plus a `CleaningStats`
report so the pipeline can record what it did. The same operation
works whether the input is a thousand samples or a million; we use
Pandas internally because it's the standard for this kind of
tabular work.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Iterable, Optional

import pandas as pd

from backend.telemetry.schema import TelemetrySample
from analytics.anomaly_detection.detector import BOUNDS


# Channels that must be present and finite on every sample.
REQUIRED: tuple[str, ...] = ("timestamp", "speed", "rpm", "gear",
                              "throttle", "brake")

# Optional channels we'll forward-fill across short gaps.
OPTIONAL_FILL: tuple[str, ...] = (
    "distance", "x", "y", "lat_g", "long_g",
    "tire_temp_fl", "tire_temp_fr", "tire_temp_rl", "tire_temp_rr",
    "battery_soc", "battery_temp",
)


@dataclass
class CleaningStats:
    n_in: int = 0
    n_out: int = 0
    n_dropped_missing_required: int = 0
    n_dropped_duplicates: int = 0
    n_dropped_bounds: int = 0
    n_clipped_inputs: int = 0
    n_filled_gaps: int = 0
    columns_filled: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def samples_to_df(samples: Iterable[TelemetrySample]) -> pd.DataFrame:
    return pd.DataFrame([s.model_dump() for s in samples])


def df_to_samples(df: pd.DataFrame) -> list[TelemetrySample]:
    out: list[TelemetrySample] = []
    for rec in df.to_dict(orient="records"):
        # Pydantic rejects NaN for optional float fields — convert to None.
        for k, v in list(rec.items()):
            if isinstance(v, float) and (v != v):       # NaN check
                rec[k] = None
        out.append(TelemetrySample(**rec))
    return out


def clean_samples(samples: Iterable[TelemetrySample],
                  *, max_gap: int = 3
                  ) -> tuple[list[TelemetrySample], CleaningStats]:
    """End-to-end cleaning. Returns (cleaned_samples, stats)."""
    df = samples_to_df(samples)
    return clean_dataframe(df, max_gap=max_gap)


def clean_dataframe(df: pd.DataFrame, *, max_gap: int = 3
                    ) -> tuple[list[TelemetrySample], CleaningStats]:
    """Same as `clean_samples` but takes a DataFrame directly — useful
    for ingesting CSV files."""
    stats = CleaningStats(n_in=len(df))
    if df.empty:
        stats.n_out = 0
        return [], stats

    # 1) drop rows with missing required fields
    before = len(df)
    df = df.dropna(subset=list(REQUIRED))
    stats.n_dropped_missing_required = before - len(df)

    # 2) sort + de-duplicate by (session_id, timestamp)
    sort_cols = [c for c in ("session_id", "timestamp") if c in df.columns]
    df = df.sort_values(by=sort_cols).reset_index(drop=True)
    if "timestamp" in df.columns:
        before = len(df)
        subset = ["session_id", "timestamp"] if "session_id" in df.columns else ["timestamp"]
        df = df.drop_duplicates(subset=subset, keep="last").reset_index(drop=True)
        stats.n_dropped_duplicates = before - len(df)

    # 3) forward-fill short gaps in optional channels
    fill_cols = [c for c in OPTIONAL_FILL if c in df.columns]
    filled_any = False
    for col in fill_cols:
        if df[col].isna().any():
            n_before = int(df[col].isna().sum())
            df[col] = df[col].ffill(limit=max_gap)
            n_after = int(df[col].isna().sum())
            filled = n_before - n_after
            if filled > 0:
                stats.n_filled_gaps += filled
                stats.columns_filled.append(col)
                filled_any = True
    if filled_any:
        stats.columns_filled = sorted(set(stats.columns_filled))

    # 4) clip driver inputs + SoC to [0,1]
    n_clipped = 0
    for col in ("throttle", "brake", "battery_soc"):
        if col in df.columns:
            mask_low = df[col] < 0
            mask_hi = df[col] > 1
            n_clipped += int(mask_low.sum()) + int(mask_hi.sum())
            df[col] = df[col].clip(lower=0.0, upper=1.0)
    stats.n_clipped_inputs = n_clipped

    # 5) drop rows that violate physical bounds after clipping
    keep = pd.Series([True] * len(df), index=df.index)
    for col, (lo, hi) in BOUNDS.items():
        if col not in df.columns:
            continue
        # Only enforce where the value is non-null; OPTIONAL channels can
        # legitimately be NaN.
        series = df[col]
        mask = series.notna() & ((series < lo) | (series > hi))
        keep &= ~mask
    stats.n_dropped_bounds = int((~keep).sum())
    df = df[keep].reset_index(drop=True)

    cleaned = df_to_samples(df)
    stats.n_out = len(cleaned)
    return cleaned, stats
