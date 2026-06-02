# Backend image — Stage 4: FastAPI + WebSocket + Postgres/SQLite repository
# + pipelines.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install -r /app/requirements.txt

# Copy only the directories we need at build time. Volume mounts in
# docker-compose can override these for dev.
COPY backend     /app/backend
COPY analytics   /app/analytics
COPY pipelines   /app/pipelines
COPY frontend    /app/frontend

EXPOSE 8000
ENV TELEMETRY_DB=/data/telemetry.db
ENV TELEMETRY_HZ=20
VOLUME ["/data"]

CMD ["python", "-m", "backend", "--host", "0.0.0.0", "--port", "8000"]
