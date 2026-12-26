"""Ingestion jobs: idempotent creation, one runner at a time, crash recovery.

Lifecycle: queued → running → succeeded | partial | failed.
- `create_job` is idempotent on (organisation, idempotency_key).
- `run_job` claims a queued job atomically and increments `attempts`. It commits one
  transaction per document, which also records the heartbeat and progress, and it checks
  that it still owns the job (same attempt) on every document.
- `requeue_stale` (Celery beat) returns a job whose heartbeat is older than 5 minutes to
  `queued`, or marks it `failed` after 3 attempts. Because every document import is
  idempotent, a rerun after a crash creates no duplicates.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import text

from synapse.db.session import TenantRole, get_engine, tenant_session
from synapse.ingestion.connector import Connector, ReportsFailures
from synapse.ingestion.importer import EnqueueExtraction, import_item
from synapse.observability.logging import get_logger
from synapse.observability.metrics import DOCUMENTS, JOBS

STALE_AFTER = timedelta(minutes=5)
MAX_ATTEMPTS = 3

JobState = Literal["succeeded", "partial", "failed", "not_claimed", "lost"]

log = get_logger(__name__)


class JobLost(Exception):
    """Another attempt took over this job (our heartbeat went stale)."""


@dataclass
class JobReport:
    job_id: UUID
    state: JobState
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    failed: int = 0
    error_code: str | None = None

    @property
    def seen(self) -> int:
        return self.created + self.updated + self.unchanged + self.skipped + self.failed


async def create_job(
    org_id: UUID, repo_id: UUID, idempotency_key: str, *, role: TenantRole = "worker"
) -> UUID:
    async with tenant_session(org_id, None, role) as s:
        job_id: UUID | None = (
            await s.execute(
                text(
                    "INSERT INTO ingestion_jobs (organization_id, repository_id, idempotency_key) "
                    "VALUES (:o, :r, :k) ON CONFLICT (organization_id, idempotency_key) "
                    "DO NOTHING RETURNING id"
                ),
                {"o": org_id, "r": repo_id, "k": idempotency_key},
            )
        ).scalar_one_or_none()
        if job_id is None:
            job_id = (
                await s.execute(
                    text("SELECT id FROM ingestion_jobs WHERE idempotency_key = :k"),
                    {"k": idempotency_key},
                )
            ).scalar_one()
    return job_id


async def last_success_started_at(org_id: UUID, repo_id: UUID) -> datetime | None:
    async with tenant_session(org_id, None, "worker") as s:
        value: datetime | None = (
            await s.execute(
                text(
                    "SELECT max(started_at) FROM ingestion_jobs "
                    "WHERE repository_id = :r AND state = 'succeeded'"
                ),
                {"r": repo_id},
            )
        ).scalar_one()
    return value


_PROGRESS = {
    "created": "documents_created",
    "updated": "documents_updated",
    "unchanged": "documents_unchanged",
    "skipped": "documents_skipped",
}


async def run_job(
    job_id: UUID,
    org_id: UUID,
    connector: Connector,
    *,
    enqueue_extraction: EnqueueExtraction,
) -> JobReport:
    async with tenant_session(org_id, None, "worker") as s:
        claimed = (
            await s.execute(
                text(
                    "UPDATE ingestion_jobs SET state = 'running', attempts = attempts + 1, "
                    "heartbeat_at = now(), started_at = coalesce(started_at, now()), "
                    "documents_seen = 0, documents_failed = 0, documents_created = 0, "
                    "documents_updated = 0, documents_unchanged = 0, documents_skipped = 0, "
                    "error_code = NULL "
                    "WHERE id = :j AND state = 'queued' RETURNING repository_id, attempts"
                ),
                {"j": job_id},
            )
        ).one_or_none()
    if claimed is None:
        log.info("job_not_claimed", job_id=str(job_id))
        return JobReport(job_id, "not_claimed")
    repo_id, attempt = claimed.repository_id, claimed.attempts
    report = JobReport(job_id, "succeeded")
    since = await last_success_started_at(org_id, repo_id)
    log.info("job_started", job_id=str(job_id), attempt=attempt, incremental=since is not None)

    owned = {"j": job_id, "a": attempt}
    try:
        for item in connector.fetch(since):
            try:
                async with tenant_session(org_id, None, "worker") as s:
                    outcome = await import_item(
                        s, repo_id, item, enqueue_extraction=enqueue_extraction
                    )
                    column = _PROGRESS[outcome]
                    still_ours = await s.execute(
                        text(
                            f"UPDATE ingestion_jobs SET heartbeat_at = now(), "  # noqa: S608
                            f"documents_seen = documents_seen + 1, {column} = {column} + 1 "
                            "WHERE id = :j AND attempts = :a AND state = 'running' RETURNING 1"
                        ),
                        owned,
                    )
                    if still_ours.scalar_one_or_none() is None:
                        raise JobLost  # rolls this document back; the new attempt redoes it
                setattr(report, outcome, getattr(report, outcome) + 1)
                DOCUMENTS.labels(outcome).inc()
            except JobLost:
                raise
            except Exception as exc:
                report.failed += 1
                DOCUMENTS.labels("failed").inc()
                report.error_code = report.error_code or type(exc).__name__
                log.warning("document_import_failed", job_id=str(job_id), error=type(exc).__name__)
                async with tenant_session(org_id, None, "worker") as s:
                    await s.execute(
                        text(
                            "UPDATE ingestion_jobs SET heartbeat_at = now(), "
                            "documents_seen = documents_seen + 1, "
                            "documents_failed = documents_failed + 1 "
                            "WHERE id = :j AND attempts = :a"
                        ),
                        owned,
                    )
    except JobLost:
        log.warning("job_lost", job_id=str(job_id), attempt=attempt)
        report.state = "lost"
        return report
    except Exception as exc:  # the connector itself failed (network, auth, ...)
        report.state = "failed"
        report.error_code = type(exc).__name__
        log.error("job_failed", job_id=str(job_id), error=type(exc).__name__)

    if report.state != "failed":
        connector_failures = connector.failures if isinstance(connector, ReportsFailures) else []
        if report.failed or connector_failures:
            report.state = "partial"
            report.error_code = report.error_code or connector_failures[0]
    async with tenant_session(org_id, None, "worker") as s:
        await s.execute(
            text(
                "UPDATE ingestion_jobs SET state = :state, error_code = :err, "
                "heartbeat_at = now(), finished_at = now() "
                "WHERE id = :j AND attempts = :a AND state = 'running'"
            ),
            {**owned, "state": report.state, "err": report.error_code},
        )
    JOBS.labels(report.state).inc()
    log.info(
        "job_finished",
        job_id=str(job_id),
        state=report.state,
        created=report.created,
        updated=report.updated,
        unchanged=report.unchanged,
        failed=report.failed,
    )
    return report


async def requeue_stale(now: datetime) -> list[tuple[UUID, UUID, str]]:
    """Requeue (or fail) jobs whose heartbeat is older than STALE_AFTER, and return queued
    jobs that no worker has picked up since then, to be sent again. Returns
    (job_id, organization_id, new_state) for each job changed."""
    async with get_engine("worker").begin() as conn:
        rows = await conn.execute(
            text("SELECT job_id, organization_id, new_state FROM requeue_stale_jobs(:c, :m)"),
            {"c": now - STALE_AFTER, "m": MAX_ATTEMPTS},
        )
        result = [(r.job_id, r.organization_id, r.new_state) for r in rows]
    for job_id, _, state in result:
        log.warning("job_requeued", job_id=str(job_id), new_state=state)
    return result
