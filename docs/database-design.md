# Database design

> Source of truth: `backend/migrations/versions/`. This document explains it. PLAN.md §7 is the reviewed design. Differences are listed in ADR-0003, plus migration 0002 below.

## Roles
| Role | Used by | Notes |
|---|---|---|
| `synapse_owner` | Alembic migrations, `synapse-admin` | Owns every table, so it is not subject to RLS. Operator use only |
| `synapse_app` | API | `NOBYPASSRLS`; owns nothing; sees only readable documents and decisions |
| `synapse_worker` | Celery worker | `NOBYPASSRLS`; owns nothing; sees all documents of the current organisation |

The roles are created by `infra/docker/initdb/01-roles.sh`. The `vector` extension is created there too, by the superuser.

## Tenant context
`tenant_session(org_id, user_id, role)` runs `set_config('app.org_id', …, true)` and `set_config('app.user_id', …, true)` inside the transaction. Policies call `app_org()` and `app_user()`. Outside a transaction that set them, both are NULL and every tenant policy matches nothing.

## Tables
| Group | Tables | Key points |
|---|---|---|
| Tenancy | `organizations`, `users`, `memberships` | Role lives on `memberships` only. Password hashes are reachable only via `find_login()` |
| Sources | `repositories`, `source_documents`, `document_acl` | `raw_content` is the stored text that every offset refers to. `checksum = sha256(raw_content)` |
| Search | `document_chunks`, `term_postings`, `embedding_models`, `embeddings` | Chunks are exact slices of `raw_content`. Postings hold Sudachi terms and their tf. Embeddings record their model revision |
| Knowledge | `graph_nodes`, `decisions`, `entities`, `decision_statements`, `decision_evidence`, `relationships` | Every vertex has a `graph_nodes` row, so edges have real foreign keys. Statements carry `provenance` (`explicit` or `inferred`). `SUPPORTED_BY` is derived from `decision_evidence`, never stored |
| Operations | `ingestion_jobs`, `audit_logs` | Jobs are idempotent per `(organization_id, idempotency_key)`. Audit logs are append-only |

Every tenant table has `organization_id`. References use composite foreign keys `(organization_id, id)`, so a row cannot point into another organisation, not even as the owner.

## Rules enforced by the database
| Rule | Mechanism | Test |
|---|---|---|
| Tenant isolation, read and write | `tenant` policy `USING` + `WITH CHECK` on every tenant table | `test_other_org_sees_nothing`, `test_cross_tenant_write_rejected` |
| No context, no rows | `app_org()` is NULL | `test_missing_context_sees_nothing` |
| Restricted documents | `acl` RESTRICTIVE policies on documents → chunks → postings → embeddings | `test_restricted_document_hidden` |
| Derived records follow their sources | `decision_readable()` on decisions, statements, evidence, edges and graph nodes; entities only through a readable edge | `test_derived_decision_hidden`, `test_entity_name_hidden`, `test_restricted_decision_node_hidden` |
| `explicit` needs evidence | Deferred constraint trigger, checked at commit | `test_explicit_without_evidence_rejected`, `test_inferred_cannot_become_explicit` |
| Deleting a document deletes derived decisions | `BEFORE DELETE` trigger on `source_documents` | `test_deleting_document_deletes_decisions` |
| Audit log is append-only | UPDATE and DELETE revoked | `test_audit_log_is_append_only` |
| New tables cannot forget RLS | Catalogue-driven schema test | `test_every_tenant_table_has_rls` |

## Migration 0002 (not in PLAN.md §7)
- `ingestion_jobs.started_at`, `finished_at`: `since` for incremental fetches is the start of the last successful run.
- `ingestion_jobs.documents_created`, `_updated`, `_unchanged`: per-run counts for "the second run reports zero created".
- `requeue_stale_jobs(cutoff, max_attempts)`, `SECURITY DEFINER`, executable by `synapse_worker` only. The reaper must see stale jobs of every organisation, which the worker role cannot do under RLS.

## Indexes
The primary keys and unique constraints from §7, plus:
- `term_postings (chunk_id)`;
- `decision_evidence (decision_id)`, `(document_id)` and `(statement_id)`;
- `relationships (target_node_id)`;
- a partial index on running jobs' `heartbeat_at`.

Vector indexes (HNSW) are added only if the measured p95 exceeds the budget (Task 13).

## Known gaps
See ADR-0003, "Known gaps":
- deleting evidence directly is not blocked by the "explicit needs evidence" rule;
- the API role may update a colleague's locale;
- `embedding_models` is writable by both application roles;
- there are no default privileges for future tables.
