"""Initial schema, database-enforced rules and row-level security (PLAN.md §7).

The SQL below is PLAN.md §7. Any change made because a test proved the plan's SQL wrong
is marked `-- FIX:` and recorded in docs/adr/0003-row-level-security.md.

Revision ID: 0001
Revises:
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTIONS = """
CREATE EXTENSION IF NOT EXISTS vector;

CREATE FUNCTION app_org()  RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.org_id',  true), '')::uuid $$;
CREATE FUNCTION app_user() RETURNS uuid LANGUAGE sql STABLE AS
$$ SELECT nullif(current_setting('app.user_id', true), '')::uuid $$;
"""

TABLES = """
CREATE TABLE organizations (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  name text NOT NULL,
  retention_days int CHECK (retention_days > 0),            -- NULL = keep
  allow_training_providers boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE users (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  locale text NOT NULL DEFAULT 'ja' CHECK (locale IN ('ja','en'))
);
CREATE TABLE memberships (
  organization_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES users ON DELETE CASCADE,
  role text NOT NULL CHECK (role IN ('admin','reviewer','member')),
  PRIMARY KEY (organization_id, user_id)
);
CREATE TABLE repositories (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
  provider text NOT NULL CHECK (provider IN ('github','upload')),
  external_id text NOT NULL,
  processing_purpose text NOT NULL,                          -- purpose limitation
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, provider, external_id)
);
CREATE TABLE source_documents (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  repository_id uuid NOT NULL,
  source_type text NOT NULL CHECK (source_type IN
    ('adr','markdown','issue','pull_request','discussion','incident')),
  external_key text NOT NULL,                                -- file path or 'issue:123'
  url text NOT NULL,
  title text NOT NULL,
  raw_content text NOT NULL,                                 -- every offset refers to this
  checksum char(64) NOT NULL,                                -- sha256(raw_content)
  language text NOT NULL CHECK (language IN ('ja','en','mixed')),
  visibility text NOT NULL DEFAULT 'org' CHECK (visibility IN ('org','restricted')),
  source_updated_at timestamptz,
  ingested_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (organization_id, id),
  UNIQUE (organization_id, repository_id, external_key),
  FOREIGN KEY (organization_id, repository_id)
    REFERENCES repositories (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE document_acl (
  organization_id uuid NOT NULL,
  document_id uuid NOT NULL,
  user_id uuid NOT NULL,
  PRIMARY KEY (document_id, user_id),
  FOREIGN KEY (organization_id, document_id)
    REFERENCES source_documents (organization_id, id) ON DELETE CASCADE,
  FOREIGN KEY (organization_id, user_id)
    REFERENCES memberships (organization_id, user_id) ON DELETE CASCADE
);
CREATE TABLE document_chunks (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  document_id uuid NOT NULL,
  ordinal int NOT NULL,
  heading_path text NOT NULL DEFAULT '',
  start_offset int NOT NULL,
  end_offset int NOT NULL CHECK (end_offset > start_offset),
  content text NOT NULL,
  token_count int NOT NULL,                                  -- search terms, for BM25
  UNIQUE (organization_id, id),
  UNIQUE (document_id, ordinal),
  FOREIGN KEY (organization_id, document_id)
    REFERENCES source_documents (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE term_postings (
  organization_id uuid NOT NULL,
  chunk_id uuid NOT NULL,
  term text NOT NULL,
  tf int NOT NULL CHECK (tf > 0),
  PRIMARY KEY (organization_id, term, chunk_id),
  FOREIGN KEY (organization_id, chunk_id)
    REFERENCES document_chunks (organization_id, id) ON DELETE CASCADE
);
CREATE INDEX ON term_postings (chunk_id);
CREATE TABLE embedding_models (
  id smallint PRIMARY KEY,
  name text NOT NULL,
  revision text NOT NULL,                                    -- pinned Hub commit
  dimension int NOT NULL,
  UNIQUE (name, revision)
);
CREATE TABLE embeddings (
  organization_id uuid NOT NULL,
  chunk_id uuid NOT NULL,
  model_id smallint NOT NULL REFERENCES embedding_models,
  embedding vector NOT NULL,                                 -- size differs per model
  PRIMARY KEY (chunk_id, model_id),
  FOREIGN KEY (organization_id, chunk_id)
    REFERENCES document_chunks (organization_id, id) ON DELETE CASCADE
);

-- Every graph vertex has a row here, so edges keep real foreign keys.
CREATE TABLE graph_nodes (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL REFERENCES organizations ON DELETE CASCADE,
  node_type text NOT NULL CHECK (node_type IN
    ('decision','service','technology','problem','alternative','incident')),
  UNIQUE (organization_id, id)
);
CREATE TABLE decisions (
  id uuid PRIMARY KEY,
  organization_id uuid NOT NULL,
  title text NOT NULL,
  chosen_option text,
  status text NOT NULL CHECK (status IN ('proposed','accepted','superseded','deprecated')),
  rationale_status text NOT NULL CHECK (rationale_status IN ('explicit','inferred','unavailable')),
  review_status text NOT NULL DEFAULT 'pending'
    CHECK (review_status IN ('pending','approved','rejected')),
  confidence real NOT NULL CHECK (confidence BETWEEN 0 AND 1),
  decision_date date,
  extractor_version text NOT NULL,                           -- model + prompt hash
  row_version int NOT NULL DEFAULT 1,                        -- two reviewers, one decision
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, id)
    REFERENCES graph_nodes (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE entities (
  id uuid PRIMARY KEY,
  organization_id uuid NOT NULL,
  name text NOT NULL,
  normalized_name text NOT NULL,
  entity_type text NOT NULL,
  UNIQUE (organization_id, entity_type, normalized_name),
  FOREIGN KEY (organization_id, id)
    REFERENCES graph_nodes (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE decision_statements (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  decision_id uuid NOT NULL,
  kind text NOT NULL CHECK (kind IN
    ('context','problem','alternative','rationale','constraint','consequence')),
  body text NOT NULL,
  provenance text NOT NULL CHECK (provenance IN ('explicit','inferred')),
  UNIQUE (organization_id, id),
  FOREIGN KEY (organization_id, decision_id)
    REFERENCES decisions (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE decision_evidence (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  decision_id uuid NOT NULL,
  statement_id uuid,                                         -- NULL = the decision itself
  document_id uuid NOT NULL,
  start_offset int NOT NULL,
  end_offset int NOT NULL CHECK (end_offset > start_offset),
  quote text NOT NULL,
  FOREIGN KEY (organization_id, decision_id)
    REFERENCES decisions (organization_id, id) ON DELETE CASCADE,
  FOREIGN KEY (organization_id, statement_id)
    REFERENCES decision_statements (organization_id, id) ON DELETE CASCADE,
  FOREIGN KEY (organization_id, document_id)
    REFERENCES source_documents (organization_id, id) ON DELETE CASCADE
);
CREATE INDEX ON decision_evidence (decision_id);
CREATE INDEX ON decision_evidence (document_id);
CREATE INDEX ON decision_evidence (statement_id);
CREATE TABLE relationships (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  source_node_id uuid NOT NULL,
  target_node_id uuid NOT NULL CHECK (target_node_id <> source_node_id),
  relationship_type text NOT NULL CHECK (relationship_type IN
    ('AFFECTS','ADDRESSES','REJECTS','SUPERSEDES','RELATED_TO')),
  provenance text NOT NULL CHECK (provenance IN ('explicit','inferred')),
  review_status text NOT NULL DEFAULT 'pending'
    CHECK (review_status IN ('pending','approved','rejected')),
  UNIQUE (source_node_id, target_node_id, relationship_type),
  FOREIGN KEY (organization_id, source_node_id)
    REFERENCES graph_nodes (organization_id, id) ON DELETE CASCADE,
  FOREIGN KEY (organization_id, target_node_id)
    REFERENCES graph_nodes (organization_id, id) ON DELETE CASCADE
);
CREATE INDEX ON relationships (target_node_id);
CREATE TABLE ingestion_jobs (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  organization_id uuid NOT NULL,
  repository_id uuid NOT NULL,
  idempotency_key text NOT NULL,
  state text NOT NULL DEFAULT 'queued'
    CHECK (state IN ('queued','running','succeeded','partial','failed')),
  attempts int NOT NULL DEFAULT 0,
  heartbeat_at timestamptz,
  documents_seen int NOT NULL DEFAULT 0,
  documents_failed int NOT NULL DEFAULT 0,
  error_code text,                                           -- never source content
  UNIQUE (organization_id, idempotency_key),
  FOREIGN KEY (organization_id, repository_id)
    REFERENCES repositories (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE audit_logs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  organization_id uuid NOT NULL,
  actor_id uuid,                                             -- NULL = system
  action text NOT NULL,
  resource_type text NOT NULL,
  resource_id uuid,
  occurred_at timestamptz NOT NULL DEFAULT now()
);
"""

RULES = """
-- 1. 'explicit' requires evidence. Checked at commit, so rows can be inserted in any order.
CREATE FUNCTION require_evidence_for_explicit() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  IF EXISTS (SELECT 1 FROM decision_statements s
             WHERE s.id = NEW.id AND s.provenance = 'explicit')
     AND NOT EXISTS (SELECT 1 FROM decision_evidence e WHERE e.statement_id = NEW.id)
  THEN RAISE EXCEPTION 'explicit statement % has no evidence', NEW.id
       USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER explicit_needs_evidence
  AFTER INSERT OR UPDATE ON decision_statements
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW EXECUTE FUNCTION require_evidence_for_explicit();

-- 2. Deleting a document deletes every decision derived from it. Otherwise the evidence
--    row disappears and a decision from a restricted source becomes visible to everyone.
CREATE FUNCTION delete_derived_decisions() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  DELETE FROM graph_nodes WHERE id IN
    (SELECT decision_id FROM decision_evidence WHERE document_id = OLD.id);
  RETURN OLD;
END $$;
CREATE TRIGGER document_delete_cascades BEFORE DELETE ON source_documents
  FOR EACH ROW EXECUTE FUNCTION delete_derived_decisions();

-- 3. A decision is readable only if all of its evidence is.
--    SECURITY DEFINER because it must see restricted rows in order to deny access.
CREATE FUNCTION decision_readable(d uuid, u uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS $$
  SELECT NOT EXISTS (
    SELECT 1 FROM decision_evidence e JOIN source_documents s ON s.id = e.document_id
    WHERE e.decision_id = d AND s.visibility = 'restricted'
      AND NOT EXISTS (SELECT 1 FROM document_acl a
                      WHERE a.document_id = s.id AND a.user_id = u)) $$;

-- 4. Login happens before any organisation is known, so it uses one narrow function.
CREATE FUNCTION find_login(p_email text) RETURNS TABLE (id uuid, password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
$$ SELECT u.id, u.password_hash FROM users u WHERE u.email = lower(p_email) $$;
"""

GRANTS = """
GRANT USAGE ON SCHEMA public TO synapse_app, synapse_worker;
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public
  TO synapse_app, synapse_worker;
REVOKE UPDATE, DELETE ON audit_logs FROM synapse_app, synapse_worker;
REVOKE INSERT, DELETE ON organizations FROM synapse_app, synapse_worker;
REVOKE ALL ON users FROM synapse_app, synapse_worker;        -- hashes only via find_login
GRANT SELECT (id, email, locale), UPDATE (locale) ON users TO synapse_app;
REVOKE EXECUTE ON FUNCTION find_login(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION find_login(text) TO synapse_app;
"""

POLICIES = """
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['memberships','repositories','source_documents','document_acl',
    'document_chunks','term_postings','embeddings','graph_nodes','decisions','entities',
    'decision_statements','decision_evidence','relationships','ingestion_jobs','audit_logs']
  LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY tenant ON %I USING (organization_id = app_org())
                    WITH CHECK (organization_id = app_org())', t);
  END LOOP;
END $$;
ALTER TABLE organizations ENABLE ROW LEVEL SECURITY;
ALTER TABLE users ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON organizations USING (id = app_org());
CREATE POLICY own_memberships ON memberships FOR SELECT TO synapse_app
  USING (user_id = app_user());
CREATE POLICY own_orgs ON organizations FOR SELECT TO synapse_app
  USING (EXISTS (SELECT 1 FROM memberships m
                 WHERE m.organization_id = organizations.id AND m.user_id = app_user()));
CREATE POLICY colleagues ON users USING (id = app_user() OR EXISTS
  (SELECT 1 FROM memberships m WHERE m.user_id = users.id AND m.organization_id = app_org()));

-- RESTRICTIVE policies are combined with the tenant policy using AND.
-- They apply to the API role only; the worker processes all documents of one organisation.
CREATE POLICY acl ON source_documents AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (visibility = 'org' OR EXISTS (SELECT 1 FROM document_acl a
         WHERE a.document_id = source_documents.id AND a.user_id = app_user()));
CREATE POLICY acl ON document_chunks AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (EXISTS (SELECT 1 FROM source_documents d WHERE d.id = document_id));
CREATE POLICY acl ON term_postings AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (EXISTS (SELECT 1 FROM document_chunks c WHERE c.id = chunk_id));
CREATE POLICY acl ON embeddings AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (EXISTS (SELECT 1 FROM document_chunks c WHERE c.id = chunk_id));
CREATE POLICY acl ON decisions AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (decision_readable(id, app_user()));
CREATE POLICY acl ON decision_statements AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (decision_readable(decision_id, app_user()));
CREATE POLICY acl ON decision_evidence AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (decision_readable(decision_id, app_user()));
CREATE POLICY acl ON relationships AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (decision_readable(source_node_id, app_user())
     AND decision_readable(target_node_id, app_user()));
-- ADDED (not in PLAN.md §7, see ADR-0003): without this, the bare graph node of a restricted
-- decision is visible and reveals that the decision exists.
CREATE POLICY acl ON graph_nodes AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (decision_readable(id, app_user()));
-- An entity's name can come from a restricted source: show it only through a readable edge.
CREATE POLICY acl ON entities AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (EXISTS (SELECT 1 FROM relationships r
                 WHERE r.source_node_id = entities.id OR r.target_node_id = entities.id));
"""

DROP_ALL = """
DROP TABLE IF EXISTS audit_logs, ingestion_jobs, relationships, decision_evidence,
  decision_statements, entities, decisions, graph_nodes, embeddings, embedding_models,
  term_postings, document_chunks, document_acl, source_documents, repositories, memberships,
  users, organizations CASCADE;
DROP FUNCTION IF EXISTS find_login(text), decision_readable(uuid, uuid),
  delete_derived_decisions(), require_evidence_for_explicit(), app_user(), app_org();
"""


def _run(sql: str) -> None:
    # The raw DBAPI cursor with no parameters: psycopg does no placeholder parsing, so `%I`
    # in format() and `%` in RAISE reach PostgreSQL unchanged. Same transaction as Alembic.
    dbapi_connection = op.get_bind().connection.dbapi_connection
    if dbapi_connection is None:
        raise RuntimeError("no DBAPI connection")
    with dbapi_connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    for block in (FUNCTIONS, TABLES, RULES, GRANTS, POLICIES):
        _run(block)


def downgrade() -> None:
    _run(DROP_ALL)
