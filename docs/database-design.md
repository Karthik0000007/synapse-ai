# Database design

The source of truth is `backend/migrations/versions/`. This document explains it.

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
| Sources | `repositories`, `source_documents`, `document_acl`, `document_tombstones` | `raw_content` is the stored text that every offset refers to. `checksum = sha256(raw_content)`. A tombstone holds only a hash of a deleted document's key |
| Search | `document_chunks`, `term_postings`, `embedding_models`, `embeddings` | Chunks are exact slices of `raw_content`. Postings hold Sudachi terms and their tf. Embeddings record their model revision |
| Knowledge | `graph_nodes`, `decisions`, `entities`, `decision_statements`, `decision_evidence`, `relationships`, `decision_references` | Every vertex has a `graph_nodes` row, so edges have real foreign keys. Statements carry `provenance` (`explicit` or `inferred`). `SUPPORTED_BY` is derived from `decision_evidence`, never stored. `decision_references` holds "ADR-0004 replaces this" until the other decision is known |
| Operations | `ingestion_jobs`, `extraction_runs`, `audit_logs` | Jobs are idempotent per `(organization_id, idempotency_key)`. Audit logs are append-only |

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
| Every decision has evidence | Deferred constraint triggers on decisions and evidence | `test_provenance_rules.py` |
| No circles of superseded decisions | Trigger that also sees decisions the reviewer may not read | `test_review.py` |
| Names do not outlive their documents | Trigger removes entities without edges | `test_deletion.py` |
| A user changes only their own language | RESTRICTIVE policy on `users` | `test_isolation.py` |
| Audit log is append-only | UPDATE and DELETE revoked | `test_audit_log_is_append_only` |
| New tables cannot forget RLS | Catalogue-driven schema test | `test_every_tenant_table_has_rls` |

## Migrations
| Migration | Adds |
|---|---|
| 0001 | Tables, roles' privileges, row-level security, provenance rules |
| 0002 | Start, end and counts of import jobs; recovery of interrupted jobs |
| 0003 | `extraction_runs`, `decision_references`; stricter rules for evidence, circles and unused names |
| 0004 | `document_tombstones`; an older decision is valid again when its replacement is deleted; helpers for daily jobs and webhooks |
| 0005 | Two privileges that were wider than needed |
| 0006 | Whether a passage states a decision or only names the decision it replaces |

Three functions run with the owner's rights (`SECURITY DEFINER`), because their caller must act without seeing rows of an organisation: `requeue_stale_jobs` and `maintenance_organizations` for the worker, `webhook_repositories` for the API. Each returns IDs only.

## Indexes
The primary keys and unique constraints, plus:
- `term_postings (chunk_id)`;
- `decision_evidence (decision_id)`, `(document_id)` and `(statement_id)`;
- `relationships (target_node_id)`;
- a partial index on running jobs' `heartbeat_at`.

Vector search is exact. An HNSW index is added only if the measured p95 exceeds 500 ms ([ADR-0002](adr/0002-postgresql-for-vectors-and-graph.md)).

## Known gap
Privileges for future tables are not set automatically. A migration that forgets its `GRANT` fails with "permission denied", and one that forgets row-level security fails `test_every_tenant_table_has_rls`.
