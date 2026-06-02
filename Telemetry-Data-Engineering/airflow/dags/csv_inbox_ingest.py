"""Every 15 minutes — scan the inbox directory for new CSVs and ingest them.

File naming convention: `<session_id>__<freeform>.csv`. The inbox dir is
mounted into the Airflow container at /opt/airflow/inbox; the backend
container can write the same volume.

On success the file is atomically moved to `inbox/processed/` so we
don't double-ingest it on the next run.
"""

from __future__ import annotations
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from airflow import DAG                        # type: ignore
from airflow.operators.python import PythonOperator   # type: ignore


log = logging.getLogger(__name__)
INBOX_DIR = Path(os.environ.get("TELEMETRY_INBOX", "/opt/airflow/inbox"))


def _ingest_inbox(**_context) -> dict:
    from backend.database.factory import get_store
    from pipelines.ingestion.csv_ingest import ingest_csv
    from pipelines.ingestion.inbox import discover, move_to_processed
    from pipelines.pipeline import run_pipeline
    from backend.telemetry.schema import SessionInfo
    import time

    dsn = os.environ.get("TELEMETRY_DB_URL")
    if not dsn:
        raise RuntimeError("TELEMETRY_DB_URL must be set on the Airflow worker")

    files = discover(INBOX_DIR)
    if not files:
        log.info("inbox: no new files in %s", INBOX_DIR)
        return {"files": 0}

    repo = get_store(dsn)
    n_ok = 0
    n_failed = 0
    try:
        for f in files:
            try:
                with open(f.path, "rb") as fh:
                    raw = ingest_csv(fh, session_id=f.session_id)
                if repo.get_session(f.session_id) is None:
                    repo.upsert_session(SessionInfo(
                        session_id=f.session_id,
                        name=f"airflow:csv:{f.path.name}",
                        track="", vehicle="", started_at=time.time(),
                    ))
                result = run_pipeline(
                    repo, raw, session_id=f.session_id,
                    source=f"airflow:csv:{f.path.name}",
                )
                if result.status == "ok":
                    move_to_processed(f, INBOX_DIR)
                    n_ok += 1
                    log.info("inbox: %s → %d laps, %d events",
                              f.path.name, result.n_lap_metrics, result.n_events)
                else:
                    n_failed += 1
                    log.warning("inbox: %s failed (%s)", f.path.name, result.error)
            except Exception:                   # noqa: BLE001
                n_failed += 1
                log.exception("inbox: %s raised", f.path.name)
    finally:
        repo.close()
    return {"files": len(files), "ok": n_ok, "failed": n_failed}


with DAG(
    dag_id="csv_inbox_ingest",
    description="Ingest new CSVs dropped into /inbox every 15 minutes",
    start_date=datetime(2026, 1, 1),
    schedule="*/15 * * * *",
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 1,
        "retry_delay": timedelta(minutes=1),
        "owner": "telemetry-platform",
    },
    tags=["telemetry", "stage-4", "ingest"],
) as dag:
    PythonOperator(
        task_id="ingest_inbox",
        python_callable=_ingest_inbox,
    )
