"""Smoke tests for the Stage-6 capstone demo CLI."""

from __future__ import annotations
import json
from pathlib import Path

from backend.demo import run_demo


def test_run_demo_writes_every_artifact(tmp_path: Path):
    out = tmp_path / "demo"
    artifacts = run_demo(
        laps=3, hz=20.0, lap_duration_s=2.0,
        out_dir=out, clean=True,
    )
    # Artifact paths
    assert Path(artifacts["db_path"]).exists()
    assert Path(artifacts["report_path"]).exists()
    assert Path(artifacts["models_dir"]).exists()
    # Each predictor's joblib lands in models_dir/
    files = {f.name for f in Path(artifacts["models_dir"]).iterdir()}
    assert {"lap_time.joblib", "tire_life.joblib",
            "battery.joblib", "overheating.joblib"}.issubset(files)
    # Pipeline succeeded
    assert artifacts["pipeline"]["status"] == "ok"
    assert artifacts["pipeline"]["n_lap_metrics"] >= 2
    # Strategy produced a result
    assert "strategy" in artifacts
    assert "best_pit_lap" in artifacts["strategy"]


def test_run_demo_artifacts_are_json_serialisable(tmp_path: Path):
    out = tmp_path / "demo"
    artifacts = run_demo(
        laps=3, hz=20.0, lap_duration_s=2.0,
        out_dir=out, clean=True,
    )
    s = json.dumps(artifacts)
    assert "session-report.md" in s
    assert "pipeline" in s


def test_session_report_contains_expected_sections(tmp_path: Path):
    out = tmp_path / "demo"
    artifacts = run_demo(
        laps=3, hz=20.0, lap_duration_s=2.0,
        out_dir=out, clean=True,
    )
    md = Path(artifacts["report_path"]).read_text(encoding="utf-8")
    assert "# Session report" in md
    assert "## Laps" in md
    assert "## Driver consistency" in md
    assert "## Tire degradation" in md
    assert "## Anomalies" in md


def test_run_demo_clean_wipes_existing_dir(tmp_path: Path):
    out = tmp_path / "demo"
    out.mkdir()
    sentinel = out / "stale.txt"
    sentinel.write_text("delete me")
    run_demo(laps=3, hz=20.0, lap_duration_s=2.0,
              out_dir=out, clean=True)
    assert not sentinel.exists()
