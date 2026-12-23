# ADR-0003: Tenant isolation with PostgreSQL row-level security

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
Synapse is multi-tenant from the first migration (PLAN.md §2, changes 1–2). A missing `WHERE organization_id = …` in one query must not expose another company's data. Neither must a decision, entity name or edge derived from a restricted document (PLAN.md §4, item 3).

## Options
1. **Application checks only.** Every repository method filters by organisation and ACL. One forgotten filter leaks data.
2. **Schema or database per tenant.** Strong isolation, but migrations, connection pools and cross-tenant operations multiply with the number of tenants. It also does nothing for per-document ACLs inside a tenant.
3. **Application checks plus PostgreSQL RLS.** Policies read the tenant context from transaction-local settings. The application roles cannot bypass them.

## Decision
Option 3.

- **Roles.** `synapse_owner` owns every table and runs the migrations. `synapse_app` (API) and `synapse_worker` (Celery) are `NOBYPASSRLS` and own nothing. The roles come from `infra/docker/initdb/01-roles.sh`.
- **Context.** `tenant_session(org_id, user_id, role)` (`backend/src/synapse/db/session.py`) opens a transaction and calls `set_config('app.org_id', …, true)` and `set_config('app.user_id', …, true)`. Both values end with the transaction, so a pooled connection carries nothing over. With no context, `app_org()` is NULL and every tenant policy matches zero rows (fails closed).
- **Tenant policy.** Every table with `organization_id` gets `USING / WITH CHECK (organization_id = app_org())`. Composite foreign keys `(organization_id, id)` make cross-tenant references impossible even for the owner.
- **ACL policies.** `RESTRICTIVE … FOR SELECT TO synapse_app` policies hide:
  - restricted documents, and their chunks, postings and embeddings;
  - decisions, statements, evidence, edges and graph nodes whose evidence includes an unreadable document (`decision_readable`, `SECURITY DEFINER`);
  - entities that have no readable edge.
- **Worker.** The worker sees every document of its organisation. It must, to extract from them, and it never serves a user.
- **Database rules:**
  - an explicit statement needs evidence (deferred constraint trigger);
  - deleting a document deletes the decisions derived from it;
  - `audit_logs` is append-only (UPDATE and DELETE revoked);
  - password hashes are reachable only through `find_login()`, executable by `synapse_app` only.

## Verification
- `backend/tests/security/` covers the 14 tests of PLAN.md Task 2, plus:
  - explicit evidence inserted after its statement is accepted;
  - `find_login` works for the API role and is refused for the worker;
  - every table with `organization_id` has RLS on (catalogue-driven, so future tables are covered);
  - the graph-node leak below;
  - ORM models match the schema.
- Mutation check (run once by hand): weakening each of these made its own test fail:
  - the entity ACL;
  - the delete trigger;
  - the relationships ACL;
  - the chunk ACL;
  - `WITH CHECK`.

## Differences from PLAN.md §7
The SQL in §7 ran unchanged on PostgreSQL 18 with pgvector 1.0.0. The identity column on `audit_logs` needed no sequence grant. Changes made:

1. **Added `acl` policy on `graph_nodes`.** §7 left `graph_nodes` without an ACL, so `SELECT id, node_type FROM graph_nodes` showed ana that a decision from D2 exists. This is caught by `test_restricted_decision_node_hidden`. Entity nodes remain visible as bare IDs; their names stay hidden.
2. **How the migration runs the SQL.** §7 is executed through the raw psycopg cursor with no parameters. Through SQLAlchemy, psycopg treats the `%` in `format('… %I …')` and `RAISE '… % …'` as placeholders.
3. **Roles script.** `01-roles.sql` became `01-roles.sh` so that passwords come from `.env`. It also creates the `vector` extension, because pgvector is not a trusted extension and the owner cannot create it.

## Known gaps (not fixed; for the owner to decide)
- **Evidence deleted directly.** The "explicit needs evidence" trigger fires on statement INSERT and UPDATE only, so deleting the last evidence row of an explicit statement is not blocked. Task 4 always deletes the whole decision instead. A constraint trigger on `decision_evidence` DELETE would close this.
- **`users.colleagues` + `UPDATE (locale)`.** These let the API role update a colleague's locale. The API must only update `id = app_user()`. A separate UPDATE policy would enforce it.
- **`embedding_models`.** The table is global (no RLS) and writable by both application roles. It could be SELECT-only for `synapse_app`.
- **No `ALTER DEFAULT PRIVILEGES`.** Each future migration must GRANT explicitly. A missing grant fails closed (permission denied), and the RLS test catches a missing policy.

## Consequences
- Every database access needs a tenant context. Code that forgets one sees nothing, rather than everything.
- `decision_readable` runs per row on decision tables. Measure it in the Task 22 load test before adding a materialised visibility table.
- Organisations and users are created by `synapse-admin` as the owner, never by the API.

## What would change our mind
- RLS overhead on BM25 statistics or vector search is measured above the 500 ms retrieval budget and cannot be indexed away.
- A tenant needs physically separate storage (contractual data residency). Then use option 2 for that tenant.
