"""Ingestion job bookkeeping and the stale-job reaper (PLAN.md Task 4).

Not in PLAN.md §7:
- started_at / finished_at: a second run fetches only what changed since the last
  successful run started (`since`).
- documents_created / _updated / _unchanged: an import run can report "zero created".
- requeue_stale_jobs(): the reaper must see stale jobs of every organisation, but the worker
  role sees no rows without a tenant context. One narrow SECURITY DEFINER function does the
  update; only synapse_worker may execute it.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE = """
ALTER TABLE ingestion_jobs
  ADD COLUMN started_at timestamptz,
  ADD COLUMN finished_at timestamptz,
  ADD COLUMN documents_created int NOT NULL DEFAULT 0,
  ADD COLUMN documents_updated int NOT NULL DEFAULT 0,
  ADD COLUMN documents_unchanged int NOT NULL DEFAULT 0;

CREATE INDEX ingestion_jobs_running ON ingestion_jobs (heartbeat_at) WHERE state = 'running';

CREATE FUNCTION requeue_stale_jobs(p_cutoff timestamptz, p_max_attempts int)
RETURNS TABLE (job_id uuid, organization_id uuid, new_state text)
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public AS $$
  UPDATE ingestion_jobs j
     SET state      = CASE WHEN j.attempts >= p_max_attempts THEN 'failed' ELSE 'queued' END,
         error_code = CASE WHEN j.attempts >= p_max_attempts THEN 'attempts_exhausted'
                           ELSE j.error_code END
   WHERE j.state = 'running'
     AND (j.heartbeat_at IS NULL OR j.heartbeat_at < p_cutoff)
  RETURNING j.id, j.organization_id, j.state
$$;
REVOKE EXECUTE ON FUNCTION requeue_stale_jobs(timestamptz, int) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION requeue_stale_jobs(timestamptz, int) TO synapse_worker;
"""

DOWNGRADE = """
DROP FUNCTION IF EXISTS requeue_stale_jobs(timestamptz, int);
DROP INDEX IF EXISTS ingestion_jobs_running;
ALTER TABLE ingestion_jobs
  DROP COLUMN IF EXISTS started_at,
  DROP COLUMN IF EXISTS finished_at,
  DROP COLUMN IF EXISTS documents_created,
  DROP COLUMN IF EXISTS documents_updated,
  DROP COLUMN IF EXISTS documents_unchanged;
"""


def _run(sql: str) -> None:
    dbapi_connection = op.get_bind().connection.dbapi_connection
    if dbapi_connection is None:
        raise RuntimeError("no DBAPI connection")
    with dbapi_connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
