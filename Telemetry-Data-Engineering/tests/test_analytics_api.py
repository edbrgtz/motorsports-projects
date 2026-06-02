"""End-to-end tests for the Stage-3 analytics REST surface."""

from __future__ import annotations
from pathlib import Path

from fastapi.testclient import TestClient

from backend.api.app import create_app
from tests.test_lap_summary import _lap


def _app_with_laps(tmp_path: Path, sid: str = "test", n_laps: int = 3):
    app = create_app(
        db_path=tmp_path / "db.sqlite", session_id=sid,
        hz=10.0, csv_path=None, duration_s=1.0,
        autostart=False,
    )
    store = app.state.store
    # Seed a few clean laps
    lap_times = [80.0, 79.5, 80.2, 79.8, 80.0][:n_laps]
    for i, lt in enumerate(lap_times, start=1):
        for s in _lap(i, lt):
            d = s.model_dump()
            d["session_id"] = sid
            from backend.telemetry.schema import TelemetrySample
            store.append_sample(TelemetrySample(**d))
    return app


def test_analytics_laps_endpoint(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/laps")
        assert r.status_code == 200
        j = r.json()
        assert j["fastest_lap"] is not None
        assert len(j["laps"]) >= 2
        assert j["n_sectors"] == 3


def test_analytics_consistency_endpoint(tmp_path):
    app = _app_with_laps(tmp_path, n_laps=3)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/consistency")
        assert r.status_code == 200
        j = r.json()
        assert "score" in j
        assert j["lap_times"]["n_laps"] >= 2


def test_analytics_consistency_422_for_single_lap(tmp_path):
    app = _app_with_laps(tmp_path, n_laps=1)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/consistency")
        # Only one lap → can't compute σ, expect 422.
        assert r.status_code == 422


def test_analytics_tire_endpoint(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/tire")
        assert r.status_code == 200
        j = r.json()
        assert "verdict" in j
        assert "per_lap" in j


def test_analytics_anomalies_endpoint(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/anomalies?z_threshold=8.0&window=30")
        assert r.status_code == 200
        j = r.json()
        assert "anomalies" in j
        assert j["z_threshold"] == 8.0


def test_compare_endpoint(tmp_path):
    app = _app_with_laps(tmp_path, n_laps=3)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/compare?a=1&b=2")
        assert r.status_code == 200
        j = r.json()
        assert j["lap_a"] == 1 and j["lap_b"] == 2
        assert "sector_deltas" in j


def test_compare_404_for_unknown_lap(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/test/analytics/compare?a=1&b=99")
        assert r.status_code == 404


def test_report_json_endpoint(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/test/report")
        assert r.status_code == 200
        j = r.json()
        assert j["session_id"] == "test"
        assert "laps" in j and "consistency" in j and "tire" in j


def test_report_markdown_endpoint(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/test/report.md")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/plain")
        assert "# Session report" in r.text


def test_404_on_unknown_session(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/sessions/nope/analytics/laps")
        assert r.status_code == 404


def test_live_anomalies_endpoint_empty_at_start(tmp_path):
    app = _app_with_laps(tmp_path)
    with TestClient(app) as c:
        r = c.get("/live/anomalies")
        assert r.status_code == 200
        assert r.json() == {"count": 0, "anomalies": []}
