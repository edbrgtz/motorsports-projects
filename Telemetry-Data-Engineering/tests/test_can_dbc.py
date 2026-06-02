"""Tests for backend.can.dbc — DBC loading + signal mapping."""

from __future__ import annotations

from backend.can.dbc import (
    DEFAULT_DBC_PATH, SignalMapping, describe, load_dbc, message_index,
)


def test_default_dbc_file_exists():
    assert DEFAULT_DBC_PATH.exists()


def test_default_dbc_loads_with_expected_messages():
    db = load_dbc()
    names = {m.name for m in db.messages}
    expected = {
        "ECU_PWRTRAIN_1", "ECU_PWRTRAIN_2", "IMU_DYNAMICS",
        "TIRE_TEMPS", "BMS_STATE", "LAP_TIMING",
    }
    assert expected.issubset(names)


def test_message_index_is_keyed_by_frame_id():
    db = load_dbc()
    idx = message_index(db)
    assert 0x100 in idx
    assert idx[0x100].name == "ECU_PWRTRAIN_1"


def test_default_mapping_covers_required_telemetry_fields():
    m = SignalMapping.default()
    # We must have a wire path for every required TelemetrySample field
    required = {"speed", "rpm", "gear", "throttle", "brake"}
    assert required.issubset(set(m.pairs.values()))


def test_field_for_returns_none_for_unmapped_signal():
    m = SignalMapping.default()
    assert m.field_for("__nonexistent__") is None


def test_describe_shape_is_serialisable():
    desc = describe(load_dbc())
    assert isinstance(desc, list) and len(desc) >= 6
    for entry in desc:
        assert "frame_id_hex" in entry
        assert isinstance(entry["signals"], list)
        for s in entry["signals"]:
            assert "name" in s and "scale" in s
