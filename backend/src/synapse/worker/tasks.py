"""Celery tasks. Each task runs its async body in a fresh event loop and disposes the
database engines afterwards, because async connections are bound to the loop that made them."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import text

from synapse.config import Settings
from synapse.db.session import dispose_engines, tenant_session
from synapse.extraction.pipeline import extract, record_failure
from synapse.ingestion.jobs import JobReport, requeue_stale, run_job
from synapse.knowledge.deletion import organizations, retention_sweep
from synapse.llm.base import ProviderUnavailable
from synapse.llm.cache import purge_cache
from synapse.observability.logging import get_logger
from synapse.observability.tracing import outgoing_headers
from synapse.worker.app import celery_app
from synapse.worker.names import (
    EMBED_ORGANIZATION,
    EXTRACT_DOCUMENT,
    PURGE_LLM_CACHE,
    RUN_IMPORT_JOB,
)

log = get_logger(__name__)

CACHE_DAYS = 30
EXTRACTION_OVERDUE = timedelta(minutes=30)


def _run[T](body: Callable[[], Awaitable[T]]) -> T:
    async def wrapper() -> T:
        try:
            return await body()
        finally:
            await dispose_engines()

    return asyncio.run(wrapper())


def _send(task: str, *args: str) -> None:
    celery_app.send_task(task, args=list(args), headers=outgoing_headers())


def enqueue_extraction_for(org_id: UUID) -> Callable[[UUID], None]:
    return lambda document_id: _send(EXTRACT_DOCUMENT, str(org_id), str(document_id))


async def run_import(org_id: UUID, job_id: UUID) -> JobReport:
    from synapse.ingestion.sources import connector_for_job  # GitHub needs settings/token

    connector = await connector_for_job(org_id, job_id)
    return await run_job(
        job_id, org_id, connector, enqueue_extraction=enqueue_extraction_for(org_id)
    )


@celery_app.task(name=RUN_IMPORT_JOB)
def run_import_job(org_id: str, job_id: str) -> dict[str, Any]:
    report = _run(lambda: run_import(UUID(org_id), UUID(job_id)))
    if Settings().embedding_model and report.created + report.updated:
        _send(EMBED_ORGANIZATION, org_id)
    return {"state": report.state, "created": report.created, "updated": report.updated,
            "unchanged": report.unchanged, "failed": report.failed}  # fmt: skip


@celery_app.task(name=EMBED_ORGANIZATION)
def embed_organization(org_id: str) -> int:
    from synapse.retrieval.embedder import load_embedder
    from synapse.retrieval.index import embed_missing

    name = Settings().embedding_model
    return _run(lambda: embed_missing(UUID(org_id), load_embedder(name))) if name else 0


@celery_app.task(name="synapse.ingestion.requeue_stale_jobs")
def requeue_stale_jobs() -> int:
    changed = _run(lambda: requeue_stale(datetime.now(UTC)))
    for job_id, org_id, state in changed:
        if state == "queued":
            _send(RUN_IMPORT_JOB, str(org_id), str(job_id))
    return len(changed)


async def _extract(org_id: UUID, document_id: UUID) -> dict[str, Any]:
    report = await extract(org_id, document_id)
    return {"accepted": report.accepted, "rejected_no_evidence": report.rejected_no_evidence,
            "failed": report.failed, "skipped": report.skipped}  # fmt: skip


async def _give_up(org_id: UUID, document_id: UUID, code: str) -> None:
    """Keep the failure in the database, where the dashboard shows it."""
    async with tenant_session(org_id, None, "worker") as s:
        checksum = await s.execute(
            text("SELECT checksum FROM source_documents WHERE id = :d"), {"d": document_id}
        )
        found = checksum.scalar_one_or_none()
    if found is not None:
        await record_failure(org_id, document_id, found, "none", code)


@celery_app.task(name=EXTRACT_DOCUMENT, bind=True, max_retries=5)
def extract_document(self: Any, org_id: str, document_id: str) -> dict[str, Any]:
    try:
        return _run(lambda: _extract(UUID(org_id), UUID(document_id)))
    except ProviderUnavailable as exc:
        code, delay = exc.code, max(exc.retry_after or 0, 30 * 2**self.request.retries)
    if self.request.retries >= self.max_retries:
        log.error("extraction_gave_up", document_id=document_id, error=code)
        _run(lambda: _give_up(UUID(org_id), UUID(document_id), code))
        return {"accepted": 0, "rejected_no_evidence": 0, "failed": 1, "skipped": None}
    raise self.retry(countdown=min(delay, 3600))


async def overdue_extractions(now: datetime) -> list[tuple[UUID, UUID]]:
    """Documents that were never extracted, because a message was lost with Redis or because
    they were imported before a model was configured."""
    found: list[tuple[UUID, UUID]] = []
    for org_id, _ in await organizations():
        async with tenant_session(org_id, None, "worker") as s:
            rows = await s.execute(
                text(
                    "SELECT d.id FROM source_documents d "
                    "LEFT JOIN extraction_runs x ON x.document_id = d.id "
                    "WHERE (x.document_id IS NULL OR x.checksum <> d.checksum) "
                    "AND d.ingested_at < :t ORDER BY d.ingested_at LIMIT 50"
                ),
                {"t": now - EXTRACTION_OVERDUE},
            )
            found += [(org_id, d) for d in rows.scalars()]
    return found


@celery_app.task(name="synapse.extraction.requeue_overdue")
def requeue_overdue_extractions() -> int:
    if Settings().llm_provider == "none":
        return 0
    found = _run(lambda: overdue_extractions(datetime.now(UTC)))
    for org_id, document_id in found:
        _send(EXTRACT_DOCUMENT, str(org_id), str(document_id))
    return len(found)


@celery_app.task(name=PURGE_LLM_CACHE)
def purge_llm_cache() -> int:
    return purge_cache(Settings().llm_cache_dir)


@celery_app.task(name="synapse.maintenance.daily")
def daily_maintenance() -> dict[str, int]:
    """Retention periods and old cache files."""
    expired = _run(lambda: retention_sweep(datetime.now(UTC)))
    directory = Settings().llm_cache_dir
    replies = purge_cache(directory, older_than_days=0 if expired else CACHE_DAYS)
    return {"documents": expired, "cached_replies": replies}


@celery_app.task(name="synapse.ping")
def ping() -> str:
    return "pong"
