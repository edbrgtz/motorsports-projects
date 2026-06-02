"""CSV ingestion (Stage 4).

Read a CSV (or DataFrame) shaped like the project's `TelemetrySample`
schema and emit a list of `TelemetrySample`. Tolerant of common
spreadsheet quirks: stray header comments, mixed column orders, and
the sibling Lap-Time Simulator's `*_ms` / `_kmh` conventions.

Column-name aliases we accept (case-insensitive):

    timestamp  ← time_s, t, time, t_s
    speed      ← speed_ms, speed_mps
    speed_kmh  ← v_kmh                (converted to speed in m/s)
    distance   ← distance_m, dist_m
    rpm        ← engine_rpm
    gear       ← gear_n

Anything we don't recognise is dropped silently — the downstream
schema validation enforces what we actually need.
"""

from __future__ import annotations
import io
import logging
from pathlib import Path
from typing import IO, Union

import pandas as pd

from backend.telemetry.schema import TelemetrySample

log = logging.getLogger(__name__)


ALIASES: dict[str, str] = {
    "time_s": "timestamp", "t": "timestamp", "time": "timestamp", "t_s": "timestamp",
    "speed_ms": "speed", "speed_mps": "speed",
    "distance_m": "distance", "dist_m": "distance",
    "engine_rpm": "rpm",
    "gear_n": "gear",
}

# Pydantic field names of TelemetrySample we know how to set directly.
TARGET_FIELDS = set(TelemetrySample.model_fields.keys()) | {"speed_kmh"}


def read_csv(source: Union[str, Path, IO]) -> pd.DataFrame:
    """Read a CSV from a path, file-like, or bytes. Skips '#' headers."""
    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    return pd.read_csv(source, comment="#")


def _normalize_columns(df: pd.DataFrame) -> pd.DataFrame:
    """Lowercase column names, apply aliases, drop unknowns."""
    df = df.copy()
    df.columns = [c.strip().lower() for c in df.columns]
    # Apply aliases first.
    df = df.rename(columns={c: ALIASES[c] for c in df.columns if c in ALIASES})
    # If speed missing but speed_kmh present, derive it.
    if "speed" not in df.columns and "speed_kmh" in df.columns:
        df["speed"] = df["speed_kmh"] / 3.6
    # Drop columns we don't model.
    keep = [c for c in df.columns if c in TARGET_FIELDS]
    return df[keep]


def df_to_samples(df: pd.DataFrame, *, session_id: str
                  ) -> list[TelemetrySample]:
    """Convert a normalized DataFrame to a list of TelemetrySample.

    Skips rows that can't be coerced (bad dtypes, NaN required) and
    logs how many were dropped — the cleaning stage will do the same
    work more thoroughly, but this keeps `df_to_samples` standalone.
    """
    df = _normalize_columns(df)
    if "timestamp" not in df.columns:
        raise ValueError("CSV has no timestamp / time / time_s column")
    # Required for the schema:
    for col, default in (("speed", 0.0), ("rpm", 0.0), ("gear", 0),
                         ("throttle", 0.0), ("brake", 0.0)):
        if col not in df.columns:
            df[col] = default

    out: list[TelemetrySample] = []
    dropped = 0
    for rec in df.to_dict(orient="records"):
        rec.setdefault("session_id", session_id)
        # NaN → None for optional fields
        for k, v in list(rec.items()):
            if isinstance(v, float) and (v != v):
                rec[k] = None
        try:
            out.append(TelemetrySample(**rec))
        except Exception:                  # noqa: BLE001
            dropped += 1
    if dropped:
        log.warning("csv_ingest: dropped %d unparseable rows", dropped)
    return out


def ingest_csv(source: Union[str, Path, IO, bytes],
               *, session_id: str) -> list[TelemetrySample]:
    """Read + normalise + convert. Returns raw (uncleaned) samples."""
    df = read_csv(source)
    return df_to_samples(df, session_id=session_id)
