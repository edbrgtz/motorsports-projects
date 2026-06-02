"""CAN-bus ingestion (Stage 5A).

Reads CAN frames from a python-can bus (virtual, SocketCAN, PCAN, …),
decodes them via a DBC file, accumulates signal values into a rolling
TelemetrySample, and pushes the result through the same broadcaster
the synthetic generator uses.

Public entry points:

    backend.can.source.open_bus(spec)        # python-can.Bus factory
    backend.can.decoder.SlotAggregator       # signal slot-fill
    backend.can.router.CANRouter             # async task glue
    backend.can.publisher.CANPublisher       # generator → vcan
"""
