"""Tests for analytics.reports.session_report."""

from __future__ import annotations

from analytics.reports.session_report import (
    build_session_report, render_markdown,
)
from tests.test_lap_summary import _lap


def test_report_bundles_all_four_analytics():
    samples = _lap(1, 80.0) + _lap(2, 79.5) + _lap(3, 80.2)
    rep = build_session_report(samples, session_id="test")
    assert rep.sample_count == len(samples)
    assert rep.laps.fastest_lap is not None
    assert rep.consistency is not None
    assert rep.tire.n_laps_used >= 2
    # Anomalies list is well-formed even if empty
    assert isinstance(rep.anomalies, list)


def test_report_dict_is_json_serialisable():
    import json
    samples = _lap(1, 80.0) + _lap(2, 80.0)
    rep = build_session_report(samples, session_id="test")
    s = json.dumps(rep.to_dict(), default=str)
    assert "session_id" in s
    assert "laps" in s


def test_markdown_contains_section_headers():
    samples = _lap(1, 80.0) + _lap(2, 79.0) + _lap(3, 80.5)
    rep = build_session_report(samples, session_id="test")
    md = render_markdown(rep)
    assert "# Session report" in md
    assert "## Laps" in md
    assert "## Driver consistency" in md
    assert "## Tire degradation" in md
    assert "## Anomalies" in md
    assert "Optimal lap" in md


def test_markdown_handles_empty_session():
    rep = build_session_report([], session_id="empty")
    md = render_markdown(rep)
    assert "no completed laps" in md
