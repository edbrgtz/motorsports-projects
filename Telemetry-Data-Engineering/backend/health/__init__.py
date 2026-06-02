"""Autonomous telemetry monitoring (Stage 5C).

Watches the platform itself the way the platform watches the car:

    metrics  → rules  → alerts  → sinks (log, file, webhook, /ws/alerts)
                  │
                  └── watchdog → fail-safe state on /ws/health

The brief calls out these metrics explicitly:
  - camera latency
  - dropped packets
  - sensor failures
  - CPU load
  - GPU temperature

We surface those plus a handful of platform-specific ones (sample
rate, WS clients, DB write latency, CAN decode error rate).
"""
