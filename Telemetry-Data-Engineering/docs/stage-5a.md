# Stage 5A — CAN Bus Integration

This stage plugs the platform into the wire format that runs every
real race car, road car, formula-student rig, and battery management
system: the Controller Area Network (CAN) bus.

By the end of the stage the platform can:

- Open a python-can bus (virtual, SocketCAN, PCAN, …) or replay a log
- Decode incoming CAN frames against a project-shipped DBC file
- Slot-fill decoded signals into a rolling `TelemetrySample` and emit
  it through the same broadcaster the synthetic generator uses (so
  Stages 2/3/4 — dashboard, analytics, pipelines — work unchanged)
- Publish synthetic samples *as real CAN frames* on a virtual bus,
  so the entire stack can be exercised end-to-end without hardware

## Architecture

```
   ┌─────────────────┐                ┌─────────────────────────┐
   │ CANPublisher    │  CAN frames    │  CANRouter              │
   │ (demo, vcan)    ├───────────────▶│                         │
   │ generator → dbc │                │   bus reader thread     │
   │  → encode       │                │      │                  │
   └─────────────────┘                │      ▼                  │
                                      │   asyncio.Queue         │
        Real ECU / autonomous         │      │                  │
        vehicle on physical bus       │      ▼                  │
            │                         │   SlotAggregator        │
            ▼                         │      │                  │
   ┌─────────────────┐                │      ├──→ /ws/can       │
   │ SocketCAN can0 ─┼───────────────▶│      │   (decoded raw)  │
   │ PCAN_USBBUS1    │                │      ▼                  │
   │ Vector / Kvaser │                │   snapshot @ Nhz        │
   │ etc.            │                │      │                  │
   └─────────────────┘                │      ▼                  │
                                      │   TelemetryBroadcaster  │
                                      │   (Stages 2/3/4)        │
                                      └─────────────────────────┘
```

## CAN basics in one paragraph

CAN is a multi-master, message-oriented bus. Frames are short (≤ 8
bytes for classic CAN, 64 for CAN-FD), each carries an **arbitration
ID** (which doubles as priority — lower wins), and the network is
self-arbitrating: every node listens to every frame, picks out the
IDs it cares about, ignores the rest. A **DBC file** is the
team-published mapping of "ID 0x100 carries an unsigned 16-bit RPM at
bit 16, scale 1, offset 0, units rpm". Everything downstream of the
raw bus is a question of "load the DBC and decode".

## Bundled DBC — `backend/can/dbc/telemetry.dbc`

| ID    | Name              | Length | Signals |
|-------|-------------------|--------|---------|
| 0x100 | ECU_PWRTRAIN_1    | 8 B    | Speed_mps, RPM, Gear, Distance_m |
| 0x101 | ECU_PWRTRAIN_2    | 4 B    | Throttle, Brake |
| 0x110 | IMU_DYNAMICS      | 4 B    | LatAccel_g, LongAccel_g |
| 0x200 | TIRE_TEMPS        | 8 B    | TireTemp_FL/FR/RL/RR_C |
| 0x300 | BMS_STATE         | 4 B    | Battery_SoC, Battery_Temp_C |
| 0x400 | LAP_TIMING        | 8 B    | Lap, LapTime_s, Timestamp_s |

The default `SignalMapping` ties every signal to its `TelemetrySample`
field; swap in a different DBC + mapping to point at someone else's
bus.

## Configuration

| Env var | Default | Effect |
|---|---|---|
| `CAN_BUS_SPEC` | _unset_ | Enables the CAN router. Pick one of: |
|   |   | • `virtual://name` — in-process loopback (tests, demo) |
|   |   | • `socketcan://can0` — Linux SocketCAN interface |
|   |   | • `socketcand://host:port/can0` — remote SocketCAN |
|   |   | • `pcan://PCAN_USBBUS1` — PEAK PCAN-USB |
| `CAN_SESSION_ID` | `<TELEMETRY_SESSION_ID>-can` | session_id stamped on CAN samples |
| `CAN_SNAPSHOT_HZ` | `20` | TelemetrySample emit rate (0 = WS only) |
| `CAN_PERSIST` | `1` | write decoded samples to the repository |
| `CAN_DEMO_PUBLISHER` | `0` | also spin up a publisher that drives the same bus from the generator (no hardware needed) |

If `CAN_BUS_SPEC` is unset, the CAN feature is fully disabled — every
CAN REST endpoint returns 503 and the browser CAN tab renders an idle
state. The rest of the platform is unaffected.

## REST + WebSocket surface

| Method | Path | Effect |
|---|---|---|
| `GET` | `/can/status` | router state, frame/sample counters |
| `GET` | `/can/dbc` | full DBC dump + decode stats |
| `POST` | `/can/start` | start the router |
| `POST` | `/can/stop` | stop the router |
| `WS` | `/ws/can` | decoded-frame live feed |

The decoded `TelemetrySample` snapshots also flow through the existing
`/ws/telemetry`, `/ws/lap-delta` and `/ws/anomalies` channels — so the
Live / Analysis tabs work identically against a CAN feed.

## Dashboard CAN tab

A fourth tab is added: bus status, per-ID frame counters, last-seen
value per signal, live decoded-frame feed (newest first), and a
rendered view of the DBC schema.

## Docker compose

`docker/docker-compose.yml` enables CAN in demo mode by default:

```yaml
backend:
  environment:
    CAN_BUS_SPEC: virtual://telemetry-bus
    CAN_DEMO_PUBLISHER: "1"
```

To plug in real hardware on Linux, the cleanest path is:

```bash
# Host side — load + bring up SocketCAN
sudo modprobe vcan
sudo ip link add dev can0 type vcan
sudo ip link set up can0
```

…then run the backend with `--network host` and set
`CAN_BUS_SPEC=socketcan://can0`, `CAN_DEMO_PUBLISHER=0`.

For real CAN hardware (PCAN-USB, Vector VN1610, etc.), set
`CAN_BUS_SPEC` to the python-can interface URL and pass through the
USB device into the container with `--device=/dev/bus/usb`.

## Tests

```
pytest tests/test_can_dbc.py        # DBC load + mapping
pytest tests/test_can_source.py     # bus-spec parsing + vbus loopback
pytest tests/test_can_decoder.py    # SlotAggregator decoding
pytest tests/test_can_publisher.py  # generator → frames roundtrip
pytest tests/test_can_router.py     # end-to-end async test
```

All 127 tests pass.

## Why these choices

- **python-can** is the standard. Same code talks to a virtual bus,
  Linux SocketCAN, Windows PCAN, Vector, Kvaser, even socketcand
  over the network. Zero per-platform branching.
- **cantools** owns the DBC parsing and the bit-level
  encode/decode — much harder to get right by hand than it looks.
- **Slot-fill aggregator** mirrors how real teams display
  telemetry: each value persists until it's overwritten, snapshots
  are emitted on a chosen wall-clock rate. Avoids the partial-sample
  bug you get if you try to emit one sample per CAN frame.
- **Virtual-bus demo publisher** (`CAN_DEMO_PUBLISHER=1`) means the
  whole stack is exercisable on a laptop without any adapter. The
  encode path uses real DBC encoding — same code path as a real ECU.
- **WebSocket `/ws/can`** carries decoded frames so the dashboard can
  show raw activity without re-loading the DBC client-side.
