# Common operations for the Motorsport Telemetry Platform.
#
# `make help` prints the menu. Targets are intentionally one-line so a new
# user can read the file as documentation.

.PHONY: help install test test-watch serve demo demo-json \
        docker-up docker-down docker-logs docker-build \
        ingest-example train-example status clean

PY      ?= python3
DBPATH  ?= data/demo.db
PORT    ?= 8000

help:
	@grep -E '^[a-zA-Z_-]+:.*##' Makefile | sort | \
	  awk 'BEGIN {FS = ":.*##"} {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

install: ## Install Python deps into the current env
	$(PY) -m pip install -r requirements.txt

test: ## Run the full pytest suite
	$(PY) -m pytest -q

test-watch: ## Run the tests on file change (requires pytest-watch)
	$(PY) -m pytest -q --looponfail

serve: ## Run the FastAPI app locally on PORT (default 8000)
	$(PY) -m backend --port $(PORT)

demo: ## End-to-end demo: generate → ingest → analyze → train → report
	$(PY) -m backend.demo

demo-json: ## Same as demo but emit JSON for CI
	$(PY) -m backend.demo --json

ingest-example: ## POST the bundled example CSV through the upload endpoint
	@if [ ! -f frontend/dashboard/index.html ]; then \
	  echo "Run from the repo root." && exit 1; fi
	curl -s -X POST \
	  "http://localhost:$(PORT)/ingest/csv?session_id=example" \
	  -F "file=@docs/example.csv;type=text/csv" | head

train-example: ## Train + save predictive bundle for session=example
	curl -s -X POST \
	  "http://localhost:$(PORT)/predictive/train?session_id=example" | head

status: ## Hit /status against the running server
	curl -s http://localhost:$(PORT)/status

docker-up: ## Bring up the full stack (Postgres, backend, Grafana, Airflow)
	docker compose -f docker/docker-compose.yml up --build -d
	@echo "Dashboard: http://localhost:8000/dashboard"
	@echo "Grafana:   http://localhost:3000   (admin / admin)"
	@echo "Airflow:   http://localhost:8080   (admin / admin)"

docker-down: ## Tear down the stack
	docker compose -f docker/docker-compose.yml down

docker-logs: ## Follow logs from every service
	docker compose -f docker/docker-compose.yml logs -f

docker-build: ## Rebuild backend + airflow images
	docker compose -f docker/docker-compose.yml build

clean: ## Remove generated artefacts (demo dbs, models, reports)
	rm -rf data/demo data/models *.db
	find . -type d -name "__pycache__" -prune -exec rm -rf {} +
	find . -type d -name ".pytest_cache" -prune -exec rm -rf {} +
