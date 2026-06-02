"""Inbox poller (Stage 4).

A simple "drop your CSV here and we'll ingest it" workflow:

    inbox/
      <session-id>__<anything>.csv    ← new file arrives
      processed/
        <session-id>__<anything>.csv  ← we move it here after ingest

Atomic move (rename) into `processed/` is the marker that says "done";
the next poll skips files already in `processed/`.

Used by:
  - the Airflow `csv_inbox_ingest` DAG (15-min schedule)
  - manual `python -m pipelines.ingestion.inbox` for local testing
"""

from __future__ import annotations
import argparse
import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)


@dataclass
class InboxFile:
    path: Path
    session_id: str       # derived from filename


def discover(inbox_dir: Path) -> list[InboxFile]:
    """Return CSVs in `inbox_dir` (excluding the `processed/` subdir)."""
    if not inbox_dir.exists():
        return []
    out: list[InboxFile] = []
    for p in sorted(inbox_dir.glob("*.csv")):
        if p.is_file():
            out.append(InboxFile(path=p, session_id=_session_id_from(p)))
    return out


def _session_id_from(p: Path) -> str:
    """Take the stem before `__` if present, else the stem itself."""
    stem = p.stem
    return stem.split("__", 1)[0] if "__" in stem else stem


def move_to_processed(file: InboxFile, inbox_dir: Path) -> Path:
    processed = inbox_dir / "processed"
    processed.mkdir(parents=True, exist_ok=True)
    target = processed / file.path.name
    shutil.move(str(file.path), str(target))
    return target


def cli() -> None:
    p = argparse.ArgumentParser(description="List or process the inbox")
    p.add_argument("--inbox", default="inbox", help="inbox directory")
    p.add_argument("--list", action="store_true", help="list pending files")
    args = p.parse_args()
    inbox = Path(args.inbox)
    files = discover(inbox)
    if args.list:
        for f in files:
            print(f"{f.session_id}\t{f.path}")
        if not files:
            print(f"(no .csv files in {inbox})")
        return
    # Without --list, we just print the count; real ingestion is wired
    # via the pipeline orchestrator + REST/Airflow.
    print(f"{len(files)} pending file(s) in {inbox}")


if __name__ == "__main__":
    cli()
