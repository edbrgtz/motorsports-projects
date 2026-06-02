"""Tests for backend.can.publisher — generator → vcan loopback."""

from __future__ import annotations
import asyncio

import can
import pytest

from backend.can.dbc import load_dbc
from backend.can.publisher import CANPublisher
from backend.can.source import open_bus
from backend.telemetry.schema import TelemetrySample


def _sample(t: float = 1.0) -> TelemetrySample:
    return TelemetrySample(
        session_id="x", timestamp=t,
        speed=80.0, rpm=10500.0, gear=6,
        throttle=0.95, brake=0.0,
        distance=1000.0,
        lat_g=0.5, long_g=-0.2,
        tire_temp_fl=85.0, tire_temp_fr=87.0,
        tire_temp_rl=82.0, tire_temp_rr=90.0,
        battery_soc=0.78, battery_temp=52.0,
        lap=2, lap_time=80.123,
    )


def test_publish_sample_emits_six_frames_round_trip():
    """End-to-end: publisher.encode → virtual bus → cantools.decode_message."""
    spec = "virtual://pub-test"
    sniffer = open_bus(spec)
    try:
        pub = CANPublisher(bus_spec=spec)
        # Drive it synchronously, without the async stream.
        asyncio.get_event_loop_policy().new_event_loop()  # ensure no hang
        # Manually start by opening the bus
        pub._bus = open_bus(spec)
        try:
            n = pub.publish_sample(_sample())
            assert n == 6        # one per message in SAMPLE_TO_MESSAGES

            db = load_dbc()
            decoded: dict[int, dict] = {}
            for _ in range(6):
                frame = sniffer.recv(timeout=2.0)
                assert frame is not None
                msg = db.get_message_by_frame_id(frame.arbitration_id)
                decoded[frame.arbitration_id] = msg.decode(
                    bytes(frame.data), decode_choices=False,
                    allow_truncated=True,
                )
            pt1 = decoded[0x100]
            assert abs(pt1["Speed_mps"] - 80.0) < 0.05
            assert abs(pt1["RPM"] - 10500.0) < 1
            pt2 = decoded[0x101]
            assert abs(pt2["Throttle"] - 0.95) < 0.005
            tires = decoded[0x200]
            assert abs(tires["TireTemp_RR_C"] - 90.0) < 0.2
        finally:
            pub._bus.shutdown()
    finally:
        sniffer.shutdown()


def test_clip_to_signal_range_protects_encoder():
    """Out-of-range values are clipped to the DBC's min/max so encode() stays sane."""
    sample = _sample()
    sample.rpm = 999999.0           # well above 20000 max
    spec = "virtual://clip-test"
    sniffer = open_bus(spec)
    try:
        pub = CANPublisher(bus_spec=spec)
        pub._bus = open_bus(spec)
        try:
            pub.publish_sample(sample)
            # We should see the ECU_PWRTRAIN_1 frame and decoded RPM == 20000.
            db = load_dbc()
            seen_pwrtrain1 = False
            for _ in range(6):
                frame = sniffer.recv(timeout=2.0)
                if frame is None:
                    break
                if frame.arbitration_id == 0x100:
                    seen_pwrtrain1 = True
                    msg = db.get_message_by_frame_id(0x100)
                    d = msg.decode(bytes(frame.data), allow_truncated=True)
                    assert d["RPM"] <= 20000
            assert seen_pwrtrain1
        finally:
            pub._bus.shutdown()
    finally:
        sniffer.shutdown()
