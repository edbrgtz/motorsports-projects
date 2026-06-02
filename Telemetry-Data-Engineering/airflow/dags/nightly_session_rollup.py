"""Nightly batch — re-process every session that has new raw samples.

Runs at 02:00 UTC every day. For each session, recomputes lap_metrics
and session_events from the raw `samples` table — cheap because the
lap analyser is pure-Python.

Triggers a row in `ingest_runs` per session so an operator can see
"the 2026-05-27 02:00 batch processed 12 sessions in 4.3 minutes".

The DAG file lives outside the main package on purpose: Airflow's DAG
processor discovers DAGs from `$AIRFLOW_HOME/dags/`. Put this file (or
a symlink) there.
"""

from __future__ import annotations
import logging
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

# Make the project importable when the DAG runs out of the Airflow
# container.
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from airflow import DAG                        # type: ignore
from airflow.operators.python import PythonOperator   # type: ignore


log = logging.getLogger(__name__)


def _run_for_all_sessions(**_context) -> dict:
    """Iterate sessions, run the pipeline on each."""
    # Local imports — DAG file should be cheap to parse for Airflow.
    from backend.database.factory import get_store
    from pipelines.pipeline import run_pipeline_from_repo

    dsn = os.environ.get("TELEMETRY_DB_URL")
    if not dsn:
        raise RuntimeError("TELEMETRY_DB_URL must be set on the Airflow worker")
    repo = get_store(dsn)
    n_sessions = 0
    n_failed = 0
    for info in repo.list_sessions():
        n_sessions += 1
        try:
            res = run_pipeline_from_repo(
                repo, info.session_id, source="airflow:nightly_rollup",
            )
            log.info(
                "nightly: session=%s status=%s laps=%d events=%d",
                info.session_id, res.status, res.n_lap_metrics, res.n_events,
            )
            if res.status != "ok":
                n_failed += 1
        except Exception:                       # noqa: BLE001
            log.exception("nightly: session=%s failed", info.session_id)
            n_failed += 1
    repo.close()
    return {"processed": n_sessions, "failed": n_failed}


with DAG(
    dag_id="nightly_session_rollup",
    description="Recompute lap_metrics + session_events for every session",
    start_date=datetime(2026, 1, 1),
    schedule="0 2 * * *",                       # 02:00 UTC
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(minutes=2),
        "owner": "telemetry-platform",
    },
    tags=["telemetry", "stage-4", "rollups"],
) as dag:
    PythonOperator(
        task_id="rollup_all_sessions",
        python_callable=_run_for_all_sessions,
    )
