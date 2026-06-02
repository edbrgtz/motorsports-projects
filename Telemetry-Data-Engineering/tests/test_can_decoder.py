"""Tests for backend.can.decoder — SlotAggregator + frame decoding."""

from __future__ import annotations
import pytest
import can

from backend.can.dbc import SignalMapping, load_dbc
from backend.can.decoder import SlotAggregator


def _agg() -> SlotAggregator:
    return SlotAggregator(load_dbc(), SignalMapping.default(),
                           session_id="t")


def _frame(db, msg_name: str, signals: dict, timestamp: float = 0.0) -> can.Message:
    msg = db.get_message_by_name(msg_name)
    return can.Message(
        arbitration_id=msg.frame_id,
        is_extended_id=False,
        data=msg.encode(signals, scaling=True, padding=True, strict=False),
        timestamp=timestamp,
    )


def test_single_frame_decodes_into_slots():
    agg = _agg()
    db = agg.db
    pairs = agg.ingest(_frame(db, "ECU_PWRTRAIN_1",
                                {"Speed_mps": 50.0, "RPM": 8000.0,
                                 "Gear": 4, "Distance_m": 100.0}))
    assert ("Speed_mps", pytest.approx(50.0, abs=0.05)) in [
        (k, pytest.approx(v, abs=0.05)) for k, v in pairs
    ]
    assert agg.slots["speed"] == pytest.approx(50.0, abs=0.05)
    assert agg.slots["rpm"] == pytest.approx(8000.0, abs=1)
    assert agg.slots["gear"] == 4


def test_unknown_id_increments_stats():
    agg = _agg()
    pairs = agg.ingest(can.Message(arbitration_id=0xFFF,
                                    is_extended_id=False,
                                    data=b"\x00" * 8))
    assert pairs == []
    assert agg.stats.frames_unknown_id == 1
    assert agg.stats.frames_in == 1


def test_snapshot_none_until_all_required_fields_seen():
    agg = _agg()
    db = agg.db
    # Send only the powertrain-1 frame — pedals are still missing.
    agg.ingest(_frame(db, "ECU_PWRTRAIN_1",
                       {"Speed_mps": 50.0, "RPM": 8000.0,
                        "Gear": 4, "Distance_m": 0.0}))
    assert agg.snapshot() is None
    # Now send pedals — required set complete.
    agg.ingest(_frame(db, "ECU_PWRTRAIN_2",
                       {"Throttle": 0.8, "Brake": 0.0}))
    snap = agg.snapshot()
    assert snap is not None
    assert snap.speed == pytest.approx(50.0, abs=0.05)
    assert snap.throttle == pytest.approx(0.8, abs=0.01)


def test_snapshot_session_id_is_set():
    agg = _agg()
    db = agg.db
    agg.ingest(_frame(db, "ECU_PWRTRAIN_1",
                       {"Speed_mps": 30.0, "RPM": 5000.0,
                        "Gear": 3, "Distance_m": 0.0}))
    agg.ingest(_frame(db, "ECU_PWRTRAIN_2",
                       {"Throttle": 0.4, "Brake": 0.0}))
    snap = agg.snapshot()
    assert snap.session_id == "t"


def test_optional_signals_propagate_to_snapshot():
    agg = _agg()
    db = agg.db
    # Send required frames
    agg.ingest(_frame(db, "ECU_PWRTRAIN_1",
                       {"Speed_mps": 50.0, "RPM": 8000.0,
                        "Gear": 4, "Distance_m": 0.0}))
    agg.ingest(_frame(db, "ECU_PWRTRAIN_2",
                       {"Throttle": 1.0, "Brake": 0.0}))
    # And tires
    agg.ingest(_frame(db, "TIRE_TEMPS",
                       {"TireTemp_FL_C": 85.5, "TireTemp_FR_C": 90.0,
                        "TireTemp_RL_C": 80.0, "TireTemp_RR_C": 95.5}))
    snap = agg.snapshot()
    assert snap.tire_temp_fl == pytest.approx(85.5, abs=0.2)
    assert snap.tire_temp_rr == pytest.approx(95.5, abs=0.2)


def test_decode_stats_track_per_id_counts():
    agg = _agg()
    db = agg.db
    for _ in range(3):
        agg.ingest(_frame(db, "ECU_PWRTRAIN_1",
                           {"Speed_mps": 30.0, "RPM": 5000.0,
                            "Gear": 3, "Distance_m": 0.0}))
    for _ in range(2):
        agg.ingest(_frame(db, "ECU_PWRTRAIN_2",
                           {"Throttle": 0.4, "Brake": 0.0}))
    assert agg.stats.per_id_counts[0x100] == 3
    assert agg.stats.per_id_counts[0x101] == 2
    assert agg.stats.frames_decoded == 5


def test_timestamp_is_anchored_relative_to_first_frame():
    agg = _agg()
    db = agg.db
    agg.ingest(_frame(db, "ECU_PWRTRAIN_1",
                       {"Speed_mps": 50.0, "RPM": 8000.0,
                        "Gear": 4, "Distance_m": 0.0},
                       timestamp=100.0))
    agg.ingest(_frame(db, "ECU_PWRTRAIN_2",
                       {"Throttle": 1.0, "Brake": 0.0},
                       timestamp=100.05))
    snap = agg.snapshot()
    # 0.05 s into the session, not 100.05
    assert snap.timestamp == pytest.approx(0.05, abs=0.001)
