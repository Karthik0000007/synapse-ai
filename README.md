# Synapse AI

**Decision intelligence for engineering teams.** Synapse reads the places where engineering decisions get written down (architecture decision records, Markdown docs, GitHub issues and pull requests, in Japanese and English) and turns them into a searchable, access-controlled record of *what was decided and why*.

A year after a decision, the reasons for it are usually scattered across documents in two languages, and an LLM chatbot over those documents will confidently invent the missing parts. Synapse is built the other way round. Every decision is tied to the exact passage it came from, and nobody sees a decision unless they are allowed to read every document behind it. When the evidence isn't there, Synapse says so instead of guessing.

## What Synapse does

### Ingests engineering knowledge from GitHub and Markdown
- **GitHub connector:**
  - Imports repository files through the git trees API, and issues and pull requests with their comments. GitHub Discussions are available over GraphQL behind a flag.
  - Follows `Link` pagination and waits out rate limits using `x-ratelimit-reset` or `Retry-After`.
  - Each new run fetches only what changed since the last successful run.
  - The access token is held as a secret and never appears in logs or `repr()`.
- **Markdown connector:** imports local folders. ADR directories are recognised automatically.
- **Idempotent imports:**
  - Re-running an import, or running two at once, never creates duplicate documents.
  - Each document is imported in its own transaction, so a partial run leaves nothing half-written.
- **Resilient jobs:**
  - Import jobs heartbeat as they go. A worker that dies mid-import is detected, and its job is re-queued and finished cleanly, up to three attempts.
  - A forbidden or missing resource marks the job `partial` and the rest of the import continues.
- **Evidence that survives edits:**
  - When a source document changes, Synapse re-anchors existing evidence quotes to their new position.
  - If a quote has disappeared or become ambiguous, the decision built on it is withdrawn and queued for re-extraction. An audit entry is written; nothing is silently kept.

### Understands Japanese and English text
- **Shared tokenizer:** documents and queries go through the same [SudachiPy](https://github.com/WorksApplications/SudachiPy) pipeline. It normalises forms (full-width and half-width characters, `㍿`, katakana variants) and drops particles, auxiliaries and light verbs.
- **Language detection:** each document is classified as `ja`, `en` or `mixed`.
- **Faithful chunking:**
  - Every chunk is an exact slice of the stored text, so offsets always point at real characters.
  - Chunks never cross a heading, keep fenced code blocks whole, carry their heading path (`Context > Options`), and overlap at sentence boundaries.
- **Never-altered text:** stored text is never normalised. Normalisation happens only when computing search terms.

### Keeps every tenant's data apart in the database itself
- **Row-level security:**
  - PostgreSQL RLS enforces isolation on every tenant table: an organisation sees only its own rows, and restricted documents are visible only to the people on their access list.
  - The rules are enforced by the database, not left to application code that might forget a `WHERE` clause.
- **Unprivileged application roles:** the API and the worker run as separate roles. These roles own no tables, cannot bypass RLS, cannot read password hashes, and cannot rewrite the audit log.
- **Derived data follows its sources:** a decision is visible only if the reader can see **every** document it was derived from. Entities and graph nodes linked to restricted documents stay hidden too.
- **Provenance rules in the schema:**
  - An `explicit` statement cannot exist without an evidence quote, and an `inferred` one can never be promoted to `explicit`.
  - Deleting a document deletes the decisions built on it.

### Protects personal data from the start
- **Redaction before storage:**
  - Email addresses are removed before anything is stored.
  - GitHub `@handles` are replaced with stable per-organisation pseudonyms (`@user-1a2b3c4d`).
- **Logs without content:** logs carry IDs, counts, durations and error codes only, never document text, tokens or emails.
- **Licensed corpus only:** the demo corpus uses only public repositories whose licences were checked and recorded (see [Corpus](#corpus)).

## Architecture

Synapse is a **modular monolith**: one Python package (`backend/src/synapse/`) that runs as an API, a background worker and operator commands, all from one container image.

```mermaid
flowchart LR
  W[Web<br/>Next.js · SmartHR UI · ja/en] --> A[API<br/>FastAPI · role synapse_app]
  A -->|tenant_session| PG[(PostgreSQL 18 + pgvector<br/>RLS on every tenant table)]
  A -->|enqueue| R[(Redis)]
  R --> K[Worker<br/>Celery + beat · role synapse_worker]
  K -->|read-only| GH[(GitHub REST / GraphQL)]
  K -->|tenant_session| PG
  M[migrate / synapse-admin<br/>role synapse_owner] -->|DDL, operator commands| PG
```

| Layer | Technology |
|---|---|
| API | Python 3.12, FastAPI, Pydantic |
| Data | PostgreSQL 18 with pgvector, SQLAlchemy 2 (async, psycopg 3), Alembic |
| Background work | Celery with Redis, plus a beat schedule that recovers stale jobs |
| Text | SudachiPy (Japanese morphological analysis) |
| Web | Next.js 16, React 19, SmartHR UI, react-intl (Japanese and English) |
| Quality | pytest, Hypothesis, ruff, mypy (strict on core modules), import-linter, pip-audit, npm audit |

Module boundaries are enforced by `import-linter`: `domain` imports nothing else from Synapse, and `retrieval` and `answering` cannot import `ingestion`.

There's more in [`docs/`](docs/):
- [Architecture](docs/architecture.md)
- [Database design](docs/database-design.md)
- [Product requirements](docs/product-requirements.md)
- Architecture decision records in [`docs/adr/`](docs/adr/)

## Getting started

**Requirements:** Docker with Compose v2, GNU make, [uv](https://docs.astral.sh/uv/) ≥ 0.14, and Node.js ≥ 20.9. On Windows, run `make` from Git Bash.

```sh
cp .env.example .env    # development values; add GITHUB_TOKEN for higher GitHub API limits
make up                 # build and start db, redis, migrate, api, worker and web; waits until healthy
```

| Service | Address |
|---|---|
| API health | http://127.0.0.1:8000/healthz |
| API readiness (checks DB and Redis) | http://127.0.0.1:8000/readyz |
| Web | http://127.0.0.1:3000 |

### Import a repository

```sh
make ingest REPO=backstage/backstage
```

This creates the demo organisation if needed, runs the import job, and prints what changed. Run it again and nothing new is created: every document comes back `unchanged`. Repositories must be listed in [`data/corpus.yaml`](data/corpus.yaml) together with their licence.

### Operator commands

Organisations, users and repositories are created by an operator with `synapse-admin`, never through the web UI:

```sh
synapse-admin create-org | create-user | add-member | add-repo | ingest
```

### Development

```sh
make deps      # install backend (uv) and web (npm) dependencies
make test      # backend test suite: unit, integration and security (uses the synapse_test database)
make lint      # ruff, mypy, import-linter, tsc
make audit     # dependency vulnerability audit (Python and npm)
make migrate   # apply database migrations as the owner role
make help      # list every target
```

The security suite in `backend/tests/security/` tests the isolation rules described above directly against PostgreSQL. It covers:
- cross-tenant reads and writes;
- restricted documents and the decisions derived from them;
- the append-only audit log;
- role privileges.

CI runs lint, type checks, import contracts, the full test suite and both dependency audits on every push to `main` and on every pull request.

## Project layout

```
backend/
  src/synapse/
    api/            FastAPI app and health endpoints
    db/             tenant_session and ORM models
    ingestion/      connectors, redaction, chunking, importer, import jobs
    text/           language detection, Sudachi search terms, Markdown parsing
    worker/         Celery app and tasks
    observability/  structured JSON logging
    admin.py        synapse-admin CLI
  migrations/       Alembic migrations (schema, RLS policies, triggers)
  tests/            unit, integration and security tests
web/                Next.js front end (ja / en)
infra/docker/       Dockerfiles and database role initialisation
data/corpus.yaml    licensed public repositories for the demo corpus
docs/               architecture, database design, requirements, ADRs
```

## Corpus

Imported documents remain under their own licences. Each licence was checked through the GitHub licence API and recorded in [ADR-0004](docs/adr/0004-corpus-and-licences.md).

| Repository | Licence | Imported content |
|---|---|---|
| [backstage/backstage](https://github.com/backstage/backstage) | Apache-2.0 | Architecture decision records |
| [thomvaill/log4brains](https://github.com/thomvaill/log4brains) | Apache-2.0 | Architecture decision records |
| [alphagov/govuk-aws](https://github.com/alphagov/govuk-aws) | MIT | Architecture decision records |
