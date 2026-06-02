"""End-to-end tests for the Stage-5B predictive REST endpoints."""

from __future__ import annotations
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from backend.telemetry.schema import TelemetrySample
from tests.test_lap_summary import _lap


def _app(tmp_path: Path):
    return create_app(
        db_path=tmp_path / "p.db", session_id="t",
        hz=10.0, csv_path=None, duration_s=1.0,
        autostart=False,
    )


def _seed(app, sid="t", n_laps=6):
    store = app.state.store
    for i in range(1, n_laps + 1):
        for s in _lap(i, 80.0 + 0.2 * (i - 1)):
            d = s.model_dump()
            d["session_id"] = sid
            store.append_sample(TelemetrySample(**d))


def test_predict_all_returns_four_predictions(tmp_path):
    app = _app(tmp_path)
    _seed(app, sid="t", n_laps=6)
    with TestClient(app) as c:
        r = c.get("/sessions/t/predict/all")
        assert r.status_code == 200
        j = r.json()
        for k in ("lap_time", "tire_life", "battery", "overheating"):
            assert k in j
            assert "value" in j[k]
            assert "method" in j[k]


def test_predict_individual_endpoints(tmp_path):
    app = _app(tmp_path)
    _seed(app, sid="t", n_laps=6)
    with TestClient(app) as c:
        for path in (
            "/sessions/t/predict/lap-time",
            "/sessions/t/predict/tire-life",
            "/sessions/t/predict/battery",
            "/sessions/t/predict/overheating",
        ):
            r = c.get(path)
            assert r.status_code == 200, f"{path} failed: {r.text}"
            j = r.json()
            assert j["session_id"] == "t"
            assert "value" in j


def test_predict_422_when_no_complete_laps(tmp_path):
    app = _app(tmp_path)
    store = app.state.store
    store.upsert_session(
        __import__("backend.telemetry.schema", fromlist=["SessionInfo"])
            .SessionInfo(session_id="empty")
    )
    with TestClient(app) as c:
        r = c.get("/sessions/empty/predict/lap-time")
        assert r.status_code == 422


def test_predict_404_for_unknown_session(tmp_path):
    app = _app(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/missing/predict/all")
        assert r.status_code == 404


def test_strategy_pit_endpoint_ranks_options(tmp_path):
    app = _app(tmp_path)
    _seed(app, sid="t", n_laps=6)
    with TestClient(app) as c:
        r = c.get("/sessions/t/strategy/pit?horizon=8&pit_loss_s=22")
        assert r.status_code == 200
        j = r.json()
        assert "best_pit" in j and "best_energy" in j
        assert j["horizon_laps"] == 8
        assert len(j["pit_options"]) == 9
        # all energy modes returned
        modes = {e["mode"] for e in j["energy_options"]}
        assert modes == {"conserve", "balanced", "attack"}


def test_post_predictive_train_saves_models(tmp_path):
    app = _app(tmp_path)
    _seed(app, sid="t", n_laps=6)
    save_dir = tmp_path / "models"
    with TestClient(app) as c:
        r = c.post(
            f"/predictive/train?session_id=t&save_dir={save_dir}",
        )
        assert r.status_code == 200
        j = r.json()
        assert j["session_id"] == "t"
        # Files were created
        sess_dir = save_dir / "t"
        assert sess_dir.exists()
        files = {p.name for p in sess_dir.iterdir()}
        assert {"lap_time.joblib", "tire_life.joblib",
                "battery.joblib", "overheating.joblib"}.issubset(files)


def test_list_predictive_models(tmp_path):
    app = _app(tmp_path)
    _seed(app, sid="t", n_laps=6)
    save_dir = tmp_path / "models"
    with TestClient(app) as c:
        c.post(f"/predictive/train?session_id=t&save_dir={save_dir}")
        # The /predictive/models endpoint uses TELEMETRY_MODELS_DIR; we
        # don't set it here, so the global response is independent of
        # our save_dir but still a valid shape.
        r = c.get("/predictive/models")
        assert r.status_code == 200
        j = r.json()
        assert "models_dir" in j
        assert "sessions" in j
