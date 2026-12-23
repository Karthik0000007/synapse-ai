"""Celery tasks. Each task runs its async body in a fresh event loop and disposes the
database engines afterwards, because async connections are bound to the loop that made them."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from synapse.db.session import dispose_engines
from synapse.ingestion.jobs import JobReport, requeue_stale, run_job
from synapse.observability.logging import get_logger
from synapse.worker.app import celery_app

log = get_logger(__name__)

EXTRACT_DOCUMENT = "synapse.extraction.extract_document"
RUN_IMPORT_JOB = "synapse.ingestion.run_import_job"


def _run[T](body: Callable[[], Awaitable[T]]) -> T:
    async def wrapper() -> T:
        try:
            return await body()
        finally:
            await dispose_engines()

    return asyncio.run(wrapper())


def enqueue_extraction_for(org_id: UUID) -> Callable[[UUID], None]:
    def enqueue(document_id: UUID) -> None:
        celery_app.send_task(EXTRACT_DOCUMENT, args=[str(org_id), str(document_id)])

    return enqueue


async def run_import(org_id: UUID, job_id: UUID) -> JobReport:
    from synapse.ingestion.sources import connector_for_job  # GitHub needs settings/token

    connector = await connector_for_job(org_id, job_id)
    return await run_job(
        job_id, org_id, connector, enqueue_extraction=enqueue_extraction_for(org_id)
    )


@celery_app.task(name=RUN_IMPORT_JOB)
def run_import_job(org_id: str, job_id: str) -> dict[str, Any]:
    report = _run(lambda: run_import(UUID(org_id), UUID(job_id)))
    return {"state": report.state, "created": report.created, "updated": report.updated,
            "unchanged": report.unchanged, "failed": report.failed}  # fmt: skip


@celery_app.task(name="synapse.ingestion.requeue_stale_jobs")
def requeue_stale_jobs() -> int:
    changed = _run(lambda: requeue_stale(datetime.now(UTC)))
    for job_id, org_id, state in changed:
        if state == "queued":
            celery_app.send_task(RUN_IMPORT_JOB, args=[str(org_id), str(job_id)])
    return len(changed)


@celery_app.task(name=EXTRACT_DOCUMENT)
def extract_document(org_id: str, document_id: str) -> None:
    """Placeholder until Task 8 (decision extraction)."""
    log.info("extraction_not_implemented", document_id=document_id)


@celery_app.task(name="synapse.ping")
def ping() -> str:
    return "pong"


celery_app.conf.beat_schedule = {
    "requeue-stale-import-jobs": {
        "task": "synapse.ingestion.requeue_stale_jobs",
        "schedule": 60.0,
    },
}
