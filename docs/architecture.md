# Architecture

How the pieces fit together. The flows inside extraction, search and answering are in the [low-level design](low-level-design.md).

## Shape: a modular monolith (ADR-0001)
One Python package, `backend/src/synapse/`, runs as three processes from one image: the FastAPI **api**, the Celery **worker** (with beat), and one-shot **migrate** and **admin** commands. PostgreSQL holds records, the search index (term postings), vectors (pgvector) and the decision graph. Redis is the Celery broker and holds login sessions and rate limits, in memory only.

```mermaid
flowchart LR
  subgraph Browser
    W[Next.js 16 + SmartHR UI<br/>ja / en]
  end
  subgraph Backend image
    A[api<br/>FastAPI · role synapse_app]
    K[worker<br/>Celery + beat · role synapse_worker]
    M[migrate / admin<br/>role synapse_owner]
  end
  GH[(GitHub REST / GraphQL)]
  PG[(PostgreSQL 18 + pgvector<br/>RLS on every tenant table)]
  R[(Redis)]
  LLM[[LLM provider<br/>PLaMo, Sakura or local Ollama]]

  W -->|HTTPS, cookie session| A
  A -->|tenant_session| PG
  A -->|enqueue| R
  R --> K
  K -->|fetch| GH
  K -->|tenant_session| PG
  K -->|extraction| LLM
  A -->|answers| LLM
  M -->|DDL, operator commands| PG
```

## Trust boundaries
1. **Browser → web → api.** The browser talks only to the web server, which forwards `/api`. Session cookie, CSRF token, `Origin` check, role check and rate limits ([ADR-0011](adr/0011-sessions-and-keys.md)).
2. **api / worker → PostgreSQL.** Every query runs in `tenant_session(org_id, user_id, role)`, which sets transaction-local `app.org_id` / `app.user_id`. Row-level security enforces the tenant boundary and per-document ACLs in the database (ADR-0003). The application roles own no tables and cannot bypass RLS.
3. **worker → GitHub.** Read-only. The token is held as a `SecretStr`, is never logged, and is given only to the worker and admin containers.
4. **api and worker → LLM provider** ([ADR-0008](adr/0008-llm-provider.md)). The client refuses a provider that trains on inputs unless the organisation allows it, before any connection opens. The worker sends documents for extraction. The API sends a question with the passages that the asking person may read, and nothing else.
5. **GitHub → api.** Webhooks carry an HMAC signature. The delivery ID makes a repeated delivery harmless.

The [threat model](threat-model.md) lists the risks and the test behind each control.

## Module map
| Module | Responsibility |
|---|---|
| `domain` | Decisions, spans and their types. Imports nothing else from Synapse |
| `db` | `tenant_session`, ORM models that mirror the migrations |
| `text` | Language detection, Sudachi search terms, Markdown blocks, dates (和暦 included), offset maps |
| `ingestion` | Connectors (Markdown, GitHub), redaction, chunking, importer, jobs |
| `llm` | One interface for PLaMo, Sakura and Ollama; data rule, retries, circuit breaker, reply cache |
| `extraction` | Prompt, quote verification, storage of decisions, references between documents |
| `knowledge` | Review, history, supersession, graph, deletion and retention |
| `retrieval` | BM25, vectors, rank fusion, graph expansion, reranking |
| `answering` | Evidence for the prompt, generation, citation checks, abstention |
| `api` | Routes, sessions, limits, error codes, OpenAPI export |
| `worker` | Celery tasks and the schedule |
| `observability` | JSON logs, Prometheus metrics, OpenTelemetry traces |

`import-linter` checks the boundaries: `domain` imports nothing from Synapse, `retrieval` and `answering` cannot import `ingestion`, and `llm` cannot import anything that reads stored data.

## Ingestion flow
```mermaid
sequenceDiagram
  participant Op as make ingest / Celery
  participant J as jobs.run_job
  participant C as Connector
  participant I as importer.import_item
  participant DB as PostgreSQL
  Op->>J: create_job (idempotency key)
  J->>DB: claim: queued → running, attempts+1
  J->>C: fetch(since = start of last successful run)
  loop one transaction per document
    C-->>J: SourceItem
    J->>I: import_item
    I->>I: CRLF→LF, redact emails, pseudonymise @handles
    I->>DB: INSERT … ON CONFLICT DO NOTHING / SELECT … FOR UPDATE
    alt content changed
      I->>DB: re-chunk and rebuild postings, then re-anchor evidence or delete decision + audit
    end
    J->>DB: heartbeat + progress (only if this attempt still owns the job)
  end
  J->>DB: succeeded | partial | failed
  Note over J,DB: Beat: heartbeat > 5 min → queued, after 3 attempts → failed
```

Properties, each with a test in `backend/tests/integration/test_import.py`:
- A replay is a no-op.
- Concurrent imports of one item leave one document.
- A worker killed mid-job recovers with no duplicates.
- An edit above an approved quote re-anchors it.
- A removed or duplicated quote deletes the decision and queues extraction again.

## Text handling
Stored text is never normalised. Offsets always index the stored `raw_content`. Normalisation happens in two places, on copies: `search_terms` (Sudachi's normalised form, the same for documents and questions) and the matching of quotes, which keeps a map back to the original positions. A chunk is indexed together with the document's title and outer headings, but its stored text stays unchanged. Chunks are exact slices of the stored text, never cross a heading, and keep fenced code whole unless it alone exceeds the term limit.

## Web application
Next.js forwards `/api` to the FastAPI service, so the browser sees one origin and the API is not reachable from outside. The types of every request come from `docs/openapi.json`, which CI compares with the code. Evidence arrives as `{before, quote, after}`: Python counts code points and JavaScript counts UTF-16 units, so the browser never cuts text by offset.

Every text exists in Japanese and English (`web/src/messages/`), and a missing one is a type error. Japanese is the default. Times are stored in UTC and shown in Japan time to Japanese users.

## Operation
- `make up` starts the system on one machine. `docker-compose.prod.yml` adds Caddy with HTTPS and closes every other port ([deployment guide](deployment-guide.md)).
- Containers run without root, with read-only file systems and no added capabilities. Each receives only the credentials it needs.
- `make observe` starts Prometheus, Grafana and Jaeger. A trace follows a request from the API into the worker.
- The [runbook](runbook.md) covers failures, backup and restore.
