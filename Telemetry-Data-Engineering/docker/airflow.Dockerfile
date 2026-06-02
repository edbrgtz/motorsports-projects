# Airflow image with the telemetry project's dependencies baked in,
# so DAGs can `from backend.* import …` and call into the pipelines.
FROM apache/airflow:2.10.4-python3.11

USER root
# psycopg / pandas wheels already exist for 3.11 — no compile needed.
USER airflow

COPY --chown=airflow:root requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
