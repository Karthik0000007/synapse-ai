"""Deletion, retention and recovery.

- document_tombstones: a deleted document must not return with the next sync. Only a hash of
  its key is kept.
- Deleting a decision that replaced another makes the older one valid again, unless the older
  document itself says that it was replaced.
- maintenance_organizations(): the daily jobs need the list of organisations, but the worker
  role sees no rows without a tenant context.
- webhook_repositories(): a webhook names a repository, not an organisation.
- requeue_stale_jobs() also returns queued jobs whose message was lost with Redis.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

REQUEUE = """
CREATE OR REPLACE FUNCTION requeue_stale_jobs(p_cutoff timestamptz, p_max_attempts int)
RETURNS TABLE (job_id uuid, organization_id uuid, new_state text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
  UPDATE ingestion_jobs j
     SET state      = CASE WHEN j.state = 'running' AND j.attempts >= p_max_attempts
                           THEN 'failed' ELSE 'queued' END,
         error_code = CASE WHEN j.state = 'running' AND j.attempts >= p_max_attempts
                           THEN 'attempts_exhausted' ELSE j.error_code END,
         heartbeat_at = now()
   WHERE j.state IN ('running','queued')
     AND coalesce(j.heartbeat_at, j.created_at) < p_cutoff
  RETURNING j.id, j.organization_id, j.state
$$;
"""

TABLES = """
CREATE TABLE document_tombstones (
  organization_id uuid NOT NULL,
  repository_id uuid NOT NULL,
  key_hash char(64) NOT NULL,                                -- never the path or the title
  deleted_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (repository_id, key_hash),
  FOREIGN KEY (organization_id, repository_id)
    REFERENCES repositories (organization_id, id) ON DELETE CASCADE
);
ALTER TABLE document_tombstones ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON document_tombstones USING (organization_id = app_org())
  WITH CHECK (organization_id = app_org());
REVOKE ALL ON document_tombstones FROM synapse_app, synapse_worker;
GRANT SELECT, INSERT ON document_tombstones TO synapse_app, synapse_worker;

ALTER TABLE ingestion_jobs
  ADD COLUMN created_at timestamptz NOT NULL DEFAULT now(),
  ADD COLUMN documents_skipped int NOT NULL DEFAULT 0;
"""

FUNCTIONS = """
CREATE FUNCTION restore_replaced_decision() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  UPDATE decisions d SET status = 'accepted', row_version = d.row_version + 1
   WHERE d.id = OLD.target_node_id AND d.status = 'superseded'
     AND NOT EXISTS (SELECT 1 FROM relationships r
                     WHERE r.target_node_id = d.id AND r.relationship_type = 'SUPERSEDES'
                       AND r.review_status = 'approved')
     AND NOT EXISTS (SELECT 1 FROM decision_references f
                     WHERE f.decision_id = d.id AND f.direction = 'superseded_by');
  RETURN NULL;
END $$;
CREATE TRIGGER restore_replaced_decision AFTER DELETE ON relationships
  FOR EACH ROW WHEN (OLD.relationship_type = 'SUPERSEDES' AND OLD.review_status = 'approved')
  EXECUTE FUNCTION restore_replaced_decision();

CREATE FUNCTION maintenance_organizations() RETURNS TABLE (id uuid, retention_days int)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
$$ SELECT o.id, o.retention_days FROM organizations o ORDER BY o.id $$;
REVOKE EXECUTE ON FUNCTION maintenance_organizations() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION maintenance_organizations() TO synapse_worker;

CREATE FUNCTION webhook_repositories(p_name text) RETURNS TABLE (organization_id uuid, id uuid)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public AS
$$ SELECT r.organization_id, r.id FROM repositories r
   WHERE r.provider = 'github' AND lower(r.external_id) = lower(p_name) $$;
REVOKE EXECUTE ON FUNCTION webhook_repositories(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION webhook_repositories(text) TO synapse_app;
"""

DOWNGRADE = """
DROP FUNCTION IF EXISTS webhook_repositories(text);
DROP FUNCTION IF EXISTS maintenance_organizations();
DROP TRIGGER IF EXISTS restore_replaced_decision ON relationships;
DROP FUNCTION IF EXISTS restore_replaced_decision();
CREATE OR REPLACE FUNCTION requeue_stale_jobs(p_cutoff timestamptz, p_max_attempts int)
RETURNS TABLE (job_id uuid, organization_id uuid, new_state text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
  UPDATE ingestion_jobs j
     SET state      = CASE WHEN j.attempts >= p_max_attempts THEN 'failed' ELSE 'queued' END,
         error_code = CASE WHEN j.attempts >= p_max_attempts THEN 'attempts_exhausted'
                           ELSE j.error_code END
   WHERE j.state = 'running' AND (j.heartbeat_at IS NULL OR j.heartbeat_at < p_cutoff)
  RETURNING j.id, j.organization_id, j.state
$$;
ALTER TABLE ingestion_jobs
  DROP COLUMN IF EXISTS documents_skipped, DROP COLUMN IF EXISTS created_at;
DROP TABLE IF EXISTS document_tombstones;
"""


def _run(sql: str) -> None:
    # The raw cursor, without parameters: see 0001.
    dbapi_connection = op.get_bind().connection.dbapi_connection
    if dbapi_connection is None:
        raise RuntimeError("no DBAPI connection")
    with dbapi_connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    for block in (TABLES, REQUEUE, FUNCTIONS):
        _run(block)


def downgrade() -> None:
    _run(DOWNGRADE)
