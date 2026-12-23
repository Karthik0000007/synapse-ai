# ADR-0001: Modular monolith

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
Synapse has one developer and a 12-week schedule. Its parts (ingestion, extraction, retrieval, answering, review) share one data model, one tenant boundary (PostgreSQL row-level security) and one transaction story. The work is uneven: requests are short and interactive, while imports and LLM extraction are long and retryable.

## Options
1. **Microservices** (`services/ingestion`, `services/retrieval`, …). Each part deploys and scales on its own. The cost is a network hop and a schema contract between every pair, plus distributed tracing from day one. Tenant context would also have to be passed and re-checked at every boundary.
2. **Modular monolith.** One Python package, `backend/src/synapse/`, runs as two processes: the FastAPI API and the Celery worker. Module boundaries are enforced in CI with `import-linter`.
3. **Plain monolith** with no enforced boundaries. Fastest to start, but it decays: retrieval ends up importing ingestion internals, and nothing can later be split out.

## Decision
Option 2. One image (`infra/docker/backend.Dockerfile`) runs as `api`, `worker` and `migrate`. `import-linter` enforces these contracts (see `backend/pyproject.toml`):
- `synapse.domain` imports nothing else from Synapse.
- `synapse.retrieval` and `synapse.answering` never import `synapse.ingestion`.
- `api` and `worker` may import anything; they are the composition roots.

## Consequences
- One deploy, one migration history, and one place where the tenant context is set (`db/session.py`).
- The API and the worker scale separately as processes, but not as code.
- Splitting a module out later means replacing in-process calls with a queue or HTTP. The import contracts keep that possible.

## What would change our mind
- One module needs a different runtime or hardware profile that the worker cannot host, such as GPU embedding at scale.
- A second team owns a module and needs its own release cadence.
