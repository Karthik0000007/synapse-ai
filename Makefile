# Synapse AI. Run `cp .env.example .env` once, then `make up`.
# Recipes are POSIX sh (Git Bash on Windows).
SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

export PATH := $(HOME)/.local/bin:$(PATH)
UV      ?= uv
COMPOSE ?= docker compose
BACKEND := backend
WEB     := web
STRICT  := src/synapse/domain src/synapse/extraction src/synapse/retrieval src/synapse/answering

.PHONY: help up down logs test test-backend test-web e2e lint lint-backend lint-web migrate eval \
	eval-extraction eval-answers eval-db eval-errors tune load-test ingest extract embed reindex demo audit \
	deps api-docs observe results backup restore-check

STAGE ?= R1
SPLIT ?= dev
MODEL ?= cl-nagoya/ruri-v3-130m
CONFIRM ?=
LOAD_MODEL ?=
EVAL := cd $(BACKEND) && PYTHONPATH=.. $(UV) run --frozen --extra embeddings --group eval python -m

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

deps: ## Install backend (uv) and web (npm) dependencies
	cd $(BACKEND) && $(UV) sync --frozen --extra embeddings --group eval
	cd $(WEB) && npm ci --no-audit --no-fund

up: ## Build and start every service; waits until healthy
	$(COMPOSE) up -d --build --wait

down: ## Stop all services (keeps the database volume)
	$(COMPOSE) down

logs: ## Follow service logs
	$(COMPOSE) logs -f --tail=100

test: test-backend test-web ## Run all tests except the browser tests

test-web: ## Unit tests of the web app
	cd $(WEB) && npm test

e2e: ## Browser tests against a separate stack with a scripted model
	cd $(WEB) && npx playwright install chromium
	bash infra/e2e.sh

api-docs: ## Export the API reference and the types that the web app uses
	cd $(BACKEND) && $(UV) run python -m synapse.api.openapi ../docs/openapi.json
	cd $(WEB) && npx openapi-typescript ../docs/openapi.json -o src/api/schema.ts

observe: ## Start Prometheus, Grafana (:3001) and Jaeger (:16686)
	$(COMPOSE) --profile observability up -d prometheus grafana jaeger

test-backend: ## Backend tests (starts db and redis if needed)
	$(COMPOSE) up -d --wait db redis
	cd $(BACKEND) && $(UV) run pytest $(ARGS)

lint: lint-backend lint-web ## ruff, mypy, import-linter, tsc

lint-backend:
	cd $(BACKEND) && $(UV) run ruff check src tests migrations ../evaluation
	cd $(BACKEND) && $(UV) run ruff format --check src tests migrations ../evaluation
	cd $(BACKEND) && $(UV) run mypy
	cd $(BACKEND) && $(UV) run mypy --strict $(STRICT)
	cd $(BACKEND) && $(UV) run lint-imports

lint-web:
	cd $(WEB) && npx next typegen && npx tsc --noEmit && npx eslint src tests

audit: ## Dependency audit (Python and npm)
	cd $(BACKEND) && $(UV) export --frozen --no-hashes --no-emit-project > ../.audit-requirements.txt
	rc=0; cd $(BACKEND) && $(UV) run pip-audit --strict -r ../.audit-requirements.txt || rc=$$?; rm -f ../.audit-requirements.txt; exit $$rc
	cd $(WEB) && npm audit --audit-level=high

migrate: ## Apply migrations as synapse_owner
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --rm migrate

ingest: ## Import a corpus repository: make ingest REPO=backstage/backstage
	@test -n "$(REPO)" || { echo "usage: make ingest REPO=owner/name" >&2; exit 2; }
	$(COMPOSE) --profile tools run --rm admin ingest --repo $(REPO)

extract: ## Extract decisions with the configured LLM: make extract REPO=synthetic/hayate-bin
	@test -n "$(REPO)" || { echo "usage: make extract REPO=owner/name" >&2; exit 2; }
	$(COMPOSE) --profile tools run --rm admin extract --repo $(REPO)

demo: ## Create the demo users and import the synthetic company
	$(COMPOSE) --profile tools run --rm admin seed-demo

embed: ## Compute missing embeddings (needs SYNAPSE_EMBEDDING_MODEL)
	$(COMPOSE) --profile tools run --rm admin embed

reindex: ## Rebuild chunks and search terms after an upgrade that changes them
	$(COMPOSE) --profile tools run --rm admin reindex

eval-db:
	$(COMPOSE) up -d --wait db redis
	bash infra/docker/create-database.sh synapse_eval

eval: eval-db ## Measure search: make eval STAGE=R0..R5 SPLIT=dev [MODEL=...]
	$(EVAL) evaluation.runner --stage $(STAGE) --split $(SPLIT) --model $(MODEL) --confirm "$(CONFIRM)"

tune: eval-db ## Tune search parameters on the dev split
	$(EVAL) evaluation.tune --model $(MODEL)

eval-errors: eval-db ## Show where search ranks the passages it misses
	$(EVAL) evaluation.errors --model $(MODEL)

eval-extraction: eval-db ## Compare the configured model with the planted facts
	$(EVAL) evaluation.extraction

eval-answers: eval-db ## Ask the benchmark questions and write a scoring sheet
	$(EVAL) evaluation.answers --split $(SPLIT) --confirm "$(CONFIRM)"

results: ## Write the result tables of the documents from evaluation/reports/
	cd $(BACKEND) && PYTHONPATH=.. $(UV) run --no-sync python -m evaluation.summary

load-test: eval-db ## Measure search latency under load
	$(EVAL) evaluation.load --model "$(LOAD_MODEL)"

backup: ## Back up the database to backups/
	bash infra/backup.sh

restore-check: ## Prove that the newest backup can be restored
	bash infra/restore-check.sh "$$(ls -t backups/synapse-*.dump | head -1)"
