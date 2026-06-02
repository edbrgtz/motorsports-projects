"""python-can bus factory (Stage 5A).

A thin wrapper around `can.Bus(...)` so the rest of the codebase can
ask for a bus by URL-style spec and we centralise:

    virtual://name             python-can virtual interface (in-process)
    socketcan://can0           Linux SocketCAN
    socketcand://host:29536/can0
    pcan://PCAN_USBBUS1        PCAN-USB / PEAK
    file:///path/to.asc        replay an ASC/log file (read-only)
    file:///path/to.blf

The bus spec maps to `can.interface.Bus(interface=..., channel=...)`
under the hood. Returning the bus rather than a context manager lets
the caller share the same bus between a reader (router) and a writer
(publisher) — `python-can` is happy with that for virtual + socketcan.
"""

from __future__ import annotations
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union
from urllib.parse import urlparse

import can

log = logging.getLogger(__name__)


@dataclass
class BusSpec:
    interface: str         # python-can interface name
    channel: str           # channel / device / vcan name
    extra: dict             # interface-specific kwargs


def parse_spec(spec: str) -> BusSpec:
    """Turn a 'scheme://...' string into kwargs for `can.Bus`."""
    if "://" not in spec:
        # Bare name → virtual.
        return BusSpec(interface="virtual", channel=spec, extra={})
    parsed = urlparse(spec)
    scheme = parsed.scheme.lower()

    if scheme == "virtual":
        # virtual://my-bus  → channel=my-bus
        channel = parsed.netloc or parsed.path.lstrip("/") or "vcan0"
        return BusSpec(interface="virtual", channel=channel, extra={})

    if scheme == "socketcan":
        channel = parsed.netloc or parsed.path.lstrip("/") or "can0"
        return BusSpec(interface="socketcan", channel=channel, extra={})

    if scheme == "socketcand":
        # socketcand://host:port/vcan0
        host = parsed.hostname or "localhost"
        port = parsed.port or 29536
        channel = parsed.path.lstrip("/") or "vcan0"
        return BusSpec(
            interface="socketcand",
            channel=channel,
            extra={"host": host, "port": port},
        )

    if scheme == "pcan":
        channel = parsed.netloc or parsed.path.lstrip("/") or "PCAN_USBBUS1"
        return BusSpec(interface="pcan", channel=channel, extra={})

    if scheme in ("file",):
        # Treat as a log replay source — the caller uses `LogReader`,
        # not a Bus, but we still parse it consistently.
        path = parsed.path
        return BusSpec(interface="file", channel=path, extra={})

    raise ValueError(f"unsupported CAN bus spec: {spec!r}")


def open_bus(spec: Union[str, BusSpec]) -> can.BusABC:
    """Open a python-can Bus from a spec string or parsed BusSpec.

    For `file://` specs use `open_replay_reader` instead — those return
    an iterator of messages, not a writeable bus.
    """
    bs = spec if isinstance(spec, BusSpec) else parse_spec(spec)
    if bs.interface == "file":
        raise ValueError(
            "file:// specs are read-only — use open_replay_reader()")
    log.info("Opening CAN bus interface=%s channel=%s extra=%s",
              bs.interface, bs.channel, bs.extra)
    return can.interface.Bus(interface=bs.interface, channel=bs.channel,
                              **bs.extra)


def open_replay_reader(spec: Union[str, BusSpec]) -> can.LogReader:
    """Open a file:// replay source — an iterable of `can.Message`."""
    bs = spec if isinstance(spec, BusSpec) else parse_spec(spec)
    if bs.interface != "file":
        raise ValueError(f"open_replay_reader expects a file:// spec, got {bs!r}")
    return can.LogReader(bs.channel)
