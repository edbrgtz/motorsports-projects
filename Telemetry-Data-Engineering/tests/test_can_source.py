"""Tests for backend.can.source — bus spec parsing + virtual loopback."""

from __future__ import annotations
import pytest
import can

from backend.can.source import BusSpec, open_bus, parse_spec


def test_parse_virtual_default_channel():
    bs = parse_spec("virtual://my-bus")
    assert bs == BusSpec(interface="virtual", channel="my-bus", extra={})


def test_parse_bare_name_falls_back_to_virtual():
    assert parse_spec("vcan0") == BusSpec(
        interface="virtual", channel="vcan0", extra={},
    )


def test_parse_socketcan_spec():
    assert parse_spec("socketcan://can0") == BusSpec(
        interface="socketcan", channel="can0", extra={},
    )


def test_parse_socketcand_spec():
    bs = parse_spec("socketcand://host:1234/vcan0")
    assert bs.interface == "socketcand"
    assert bs.channel == "vcan0"
    assert bs.extra == {"host": "host", "port": 1234}


def test_parse_pcan_spec():
    assert parse_spec("pcan://PCAN_USBBUS1") == BusSpec(
        interface="pcan", channel="PCAN_USBBUS1", extra={},
    )


def test_unsupported_spec_raises():
    with pytest.raises(ValueError, match="unsupported"):
        parse_spec("kafka://nope")


def test_file_spec_open_bus_rejected():
    with pytest.raises(ValueError, match="read-only"):
        open_bus("file:///tmp/whatever.asc")


def test_virtual_bus_loopback():
    """Same-channel virtual buses see each other's traffic."""
    a = open_bus("virtual://looptest")
    b = open_bus("virtual://looptest")
    try:
        a.send(can.Message(arbitration_id=0x42, data=b"\x01\x02\x03\x04",
                            is_extended_id=False))
        got = b.recv(timeout=1.0)
        assert got is not None
        assert got.arbitration_id == 0x42
        assert got.data == b"\x01\x02\x03\x04"
    finally:
        a.shutdown()
        b.shutdown()
