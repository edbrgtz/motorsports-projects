"""`python -m backend` entrypoint.

Runs the Stage-2 service: FastAPI + WebSocket + background telemetry
broadcaster. Honors the same TELEMETRY_* env vars as backend.api.app.

    python -m backend                       # 0.0.0.0:8000, 20 Hz, auto-detect CSV
    python -m backend --hz 50 --port 8000   # 50 Hz stream
    python -m backend --csv path/to.csv     # replay a specific CSV
"""

from __future__ import annotations
import argparse
import logging
import os

import uvicorn


def main() -> None:
    p = argparse.ArgumentParser(description="Stage-2 telemetry service")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--hz", type=float, default=None,
                   help="samples per second (overrides TELEMETRY_HZ)")
    p.add_argument("--session", default=None,
                   help="session id (overrides TELEMETRY_SESSION_ID)")
    p.add_argument("--csv", default=None,
                   help="CSV file to replay (overrides TELEMETRY_CSV)")
    p.add_argument("--db", default=None,
                   help="SQLite path (overrides TELEMETRY_DB)")
    p.add_argument("--reload", action="store_true",
                   help="dev reload mode")
    args = p.parse_args()

    # Propagate CLI flags as env vars so the app factory picks them up.
    if args.hz is not None:         os.environ["TELEMETRY_HZ"] = str(args.hz)
    if args.session is not None:    os.environ["TELEMETRY_SESSION_ID"] = args.session
    if args.csv is not None:        os.environ["TELEMETRY_CSV"] = args.csv
    if args.db is not None:         os.environ["TELEMETRY_DB"] = args.db

    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    uvicorn.run(
        "backend.api.app:app",
        host=args.host, port=args.port,
        reload=args.reload,
        log_level=os.environ.get("LOG_LEVEL", "info").lower(),
    )


if __name__ == "__main__":
    main()
