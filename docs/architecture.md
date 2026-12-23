# Architecture

> Status: Milestone 1 (foundation and ingestion). Components that are still planned are marked *planned*.

## Shape: a modular monolith (ADR-0001)
One Python package, `backend/src/synapse/`, runs as three processes from one image: the FastAPI **api**, the Celery **worker** (with beat), and one-shot **migrate** and **admin** commands. PostgreSQL holds records, the search index (term postings), vectors (pgvector) and the decision graph. Redis is the Celery broker.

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
  LLM[[LLM provider<br/>planned, M2]]

  W -->|HTTPS, cookie session| A
  A -->|tenant_session| PG
  A -->|enqueue| R
  R --> K
  K -->|fetch| GH
  K -->|tenant_session| PG
  K -.->|planned| LLM
  M -->|DDL, operator commands| PG
```

## Trust boundaries
1. **Browser → api.** Session cookie authentication and CSRF (*planned*, Task 10).
2. **api / worker → PostgreSQL.** Every query runs in `tenant_session(org_id, user_id, role)`, which sets transaction-local `app.org_id` / `app.user_id`. Row-level security enforces the tenant boundary and per-document ACLs in the database (ADR-0003). The application roles own no tables and cannot bypass RLS.
3. **worker → GitHub.** Read-only. The token is held as a `SecretStr`, is never logged, and is given only to the worker and admin containers.
4. **worker → LLM provider** (*planned*). Only content the requesting user may read, after access control. The data rule refuses providers that train on inputs unless the organisation allows it.

## Module map
| Module | Responsibility | Status |
|---|---|---|
| `domain` | Types and rules; imports nothing else from Synapse | empty |
| `db` | `tenant_session`, ORM models mirroring the migrations | done |
| `text` | Language detection, Sudachi search terms, Markdown blocks | done |
| `ingestion` | Connectors (Markdown, GitHub), redaction, chunking, importer, jobs | done |
| `llm`, `extraction`, `knowledge`, `retrieval`, `answering` | Milestones 2–4 | planned |
| `api` | FastAPI app (`/healthz`, `/readyz`) | started |
| `worker` | Celery app and tasks | done for ingestion |
| `observability` | JSON logs with IDs and counts only | started |

`import-linter` keeps `domain` free of Synapse imports, and keeps `retrieval` and `answering` from importing `ingestion`.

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
      I->>DB: re-chunk, postings; re-anchor evidence or delete decision + audit
    end
    J->>DB: heartbeat + progress (only if this attempt still owns the job)
  end
  J->>DB: succeeded | partial | failed
  Note over J,DB: Beat: heartbeat > 5 min → queued; after 3 attempts → failed
```

Properties, each with a test in `backend/tests/integration/test_import.py`:
- A replay is a no-op.
- Concurrent imports of one item leave one document.
- A worker killed mid-job recovers with no duplicates.
- An edit above an approved quote re-anchors it.
- A removed or duplicated quote deletes the decision and queues extraction again.

## Text handling
Stored text is never normalised. Offsets always index the stored `raw_content`. Normalisation (NFKC-equivalent through Sudachi's normalised form) happens only inside `search_terms`, which serves both documents and queries. Chunks are exact slices of the stored text, never cross a heading, and keep fenced code whole unless it alone exceeds the term limit.

## Deployment (local)
`make up` builds and starts db, redis, migrate, api, worker and web.
- Containers run as non-root, with read-only root filesystems and no added capabilities.
- db and redis listen on 127.0.0.1 only.
- Each service receives only the credentials it needs.
