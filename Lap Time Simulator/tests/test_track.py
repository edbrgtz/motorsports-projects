"""Tests for the track loader."""

import numpy as np
import pandas as pd
import pytest

from track import Track


def _write_csv(tmp_path, rows):
    p = tmp_path / "t.csv"
    pd.DataFrame(rows, columns=["distance_m", "curvature_1pm"]).to_csv(p, index=False)
    return p


def test_loads_uniform_grid(tmp_path):
    csv = _write_csv(tmp_path, [(0, 0), (100, 0), (200, 0.01)])
    tr = Track.from_csv(str(csv), ds=1.0)

    assert tr.length == pytest.approx(200, abs=1.0)
    spacing = np.diff(tr.distance)
    assert np.allclose(spacing, 1.0)


def test_interpolation_preserves_curvature_endpoints(tmp_path):
    csv = _write_csv(tmp_path, [(0, 0.0), (100, 0.05)])
    tr = Track.from_csv(str(csv), ds=1.0)
    assert tr.curvature[0] == pytest.approx(0.0)
    assert tr.curvature[-1] == pytest.approx(0.05, rel=1e-3)


def test_rejects_non_monotonic_distance(tmp_path):
    csv = _write_csv(tmp_path, [(0, 0), (50, 0), (40, 0)])
    with pytest.raises(ValueError):
        Track.from_csv(str(csv), ds=1.0)


def test_curvature_sign_dropped(tmp_path):
    """Lap time is symmetric for left/right corners — loader takes abs()."""
    csv = _write_csv(tmp_path, [(0, 0.0), (50, -0.02), (100, 0.02)])
    tr = Track.from_csv(str(csv), ds=1.0)
    assert (tr.curvature >= 0).all()
