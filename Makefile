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

.PHONY: help up down logs test test-backend lint lint-backend lint-web migrate eval ingest audit deps

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

deps: ## Install backend (uv) and web (npm) dependencies
	cd $(BACKEND) && $(UV) sync --frozen
	cd $(WEB) && npm ci --no-audit --no-fund

up: ## Build and start every service; waits until healthy
	$(COMPOSE) up -d --build --wait

down: ## Stop all services (keeps the database volume)
	$(COMPOSE) down

logs: ## Follow service logs
	$(COMPOSE) logs -f --tail=100

test: test-backend ## Run all tests

test-backend: ## Backend tests (starts db and redis if needed)
	$(COMPOSE) up -d --wait db redis
	cd $(BACKEND) && $(UV) run pytest $(ARGS)

lint: lint-backend lint-web ## ruff, mypy, import-linter, tsc

lint-backend:
	cd $(BACKEND) && $(UV) run ruff check src tests migrations
	cd $(BACKEND) && $(UV) run ruff format --check src tests migrations
	cd $(BACKEND) && $(UV) run mypy
	cd $(BACKEND) && $(UV) run mypy --strict $(STRICT)
	cd $(BACKEND) && $(UV) run lint-imports

lint-web:
	cd $(WEB) && npx tsc --noEmit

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

eval: ## Run an evaluation stage (Task 11)
	@echo "make eval: not implemented until Task 11 (evaluation runner)." >&2; exit 2
