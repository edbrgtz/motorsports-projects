"""Predictive analytics REST endpoints (Stage 5B).

    GET  /sessions/{sid}/predict/lap-time     next lap prediction
    GET  /sessions/{sid}/predict/tire-life    laps until cliff
    GET  /sessions/{sid}/predict/battery      laps until SoC floor
    GET  /sessions/{sid}/predict/overheating  next peak tire temp + risk
    GET  /sessions/{sid}/predict/all          all four at once
    GET  /sessions/{sid}/strategy/pit         pit + energy plan rank
    POST /predictive/train?session_id=…       train models on a session
    GET  /predictive/models                   on-disk model metadata

Each predict endpoint is self-contained: it loads samples for the
session, builds the feature frame, fits a fresh model on the fly
(fast — pure pandas/sklearn at this size), and runs prediction. The
explicit `/predictive/train` endpoint persists the bundle to
`$TELEMETRY_MODELS_DIR/<session>/`, which is what Airflow would call
on a nightly cadence to keep "warm" models around for `/predict/*`
to load and reuse.
"""

from __future__ import annotations
import logging
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from backend.database.repository import TelemetryRepository
from analytics.lap_analysis.lap_summary import analyze_session
from analytics.predictive.features import (
    build_training_set, latest_feature_row,
)
from analytics.predictive.models import PredictorBundle, models_dir
from analytics.predictive.strategy import run_strategy

log = logging.getLogger(__name__)


def _load_samples_or_404(store: TelemetryRepository, sid: str):
    if store.get_session(sid) is None:
        raise HTTPException(404, f"unknown session {sid!r}")
    return store.all_samples(sid)


def _fit_bundle(samples) -> PredictorBundle:
    analysis = analyze_session(samples)
    df = build_training_set(analysis.laps)
    bundle = PredictorBundle.empty()
    bundle.fit(df)
    return bundle


def _latest_row_or_none(samples):
    analysis = analyze_session(samples)
    return latest_feature_row(analysis.laps)


def build_predictive_router(store: TelemetryRepository) -> APIRouter:
    router = APIRouter()

    @router.get("/sessions/{sid}/predict/lap-time")
    def predict_lap_time(sid: str) -> dict:
        samples = _load_samples_or_404(store, sid)
        row = _latest_row_or_none(samples)
        if row is None:
            raise HTTPException(422, "no complete laps yet")
        bundle = _fit_bundle(samples)
        pred = bundle.lap_time.predict(row)
        return {"session_id": sid, **pred.as_dict()}

    @router.get("/sessions/{sid}/predict/tire-life")
    def predict_tire_life(sid: str) -> dict:
        samples = _load_samples_or_404(store, sid)
        row = _latest_row_or_none(samples)
        if row is None:
            raise HTTPException(422, "no complete laps yet")
        bundle = _fit_bundle(samples)
        pred = bundle.tire_life.predict(row)
        return {"session_id": sid, **pred.as_dict()}

    @router.get("/sessions/{sid}/predict/battery")
    def predict_battery(sid: str) -> dict:
        samples = _load_samples_or_404(store, sid)
        row = _latest_row_or_none(samples)
        if row is None:
            raise HTTPException(422, "no complete laps yet")
        bundle = _fit_bundle(samples)
        pred = bundle.battery.predict(row)
        return {"session_id": sid, **pred.as_dict()}

    @router.get("/sessions/{sid}/predict/overheating")
    def predict_overheating(sid: str) -> dict:
        samples = _load_samples_or_404(store, sid)
        row = _latest_row_or_none(samples)
        if row is None:
            raise HTTPException(422, "no complete laps yet")
        bundle = _fit_bundle(samples)
        pred = bundle.overheating.predict(row)
        return {"session_id": sid, **pred.as_dict()}

    @router.get("/sessions/{sid}/predict/all")
    def predict_all(sid: str) -> dict:
        samples = _load_samples_or_404(store, sid)
        row = _latest_row_or_none(samples)
        if row is None:
            raise HTTPException(422, "no complete laps yet")
        bundle = _fit_bundle(samples)
        return {
            "session_id": sid,
            "lap_time": bundle.lap_time.predict(row).as_dict(),
            "tire_life": bundle.tire_life.predict(row).as_dict(),
            "battery": bundle.battery.predict(row).as_dict(),
            "overheating": bundle.overheating.predict(row).as_dict(),
        }

    @router.get("/sessions/{sid}/strategy/pit")
    def strategy_pit(sid: str,
                     horizon: int = Query(10, ge=1, le=200),
                     pit_loss_s: float = Query(22.0, ge=0.0, le=120.0),
                     soc_min: float = Query(0.05, ge=0.0, le=1.0),
                     ) -> dict:
        samples = _load_samples_or_404(store, sid)
        row = _latest_row_or_none(samples)
        if row is None:
            raise HTTPException(422, "no complete laps yet")
        bundle = _fit_bundle(samples)
        result = run_strategy(
            bundle, row,
            horizon=horizon, pit_loss_s=pit_loss_s, soc_min=soc_min,
        )
        return {"session_id": sid, **result.as_dict()}

    @router.post("/predictive/train")
    def post_predictive_train(
        session_id: str = Query(...),
        save_dir: Optional[str] = Query(None,
            description="override models dir"),
    ) -> dict:
        samples = _load_samples_or_404(store, session_id)
        bundle = _fit_bundle(samples)
        target_root = Path(save_dir) if save_dir else models_dir()
        target = target_root / session_id
        bundle.save(target)
        return {
            "session_id": session_id,
            "saved_to": str(target),
            "trained": {
                "lap_time": {"n": bundle.lap_time.n_train,
                             "r2": round(bundle.lap_time.r2_train, 3)},
                "tire_life": {"n": bundle.tire_life.n_train,
                              "r2": round(bundle.tire_life.r2_train, 3),
                              "slope_s_per_lap": round(
                                  bundle.tire_life.slope_s_per_lap, 4)},
                "battery":   {"n": bundle.battery.n_train,
                              "r2": round(bundle.battery.r2_train, 3),
                              "slope_per_lap": round(
                                  bundle.battery.slope, 5)},
                "overheating": {"n": bundle.overheating.n_train,
                                "r2": round(bundle.overheating.r2_train, 3)},
            },
        }

    @router.get("/predictive/models")
    def list_predictive_models() -> dict:
        root = models_dir()
        if not root.exists():
            return {"models_dir": str(root), "sessions": []}
        sessions = []
        for child in sorted(root.iterdir()):
            if not child.is_dir():
                continue
            files = [f.name for f in child.iterdir() if f.is_file()]
            sessions.append({"session_id": child.name, "files": files})
        return {"models_dir": str(root), "sessions": sessions}

    return router
