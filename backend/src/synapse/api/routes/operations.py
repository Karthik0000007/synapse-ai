"""Dashboard, repositories, imports, members and the audit log."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.api.context import Admin, Member, ServicesDep
from synapse.ingestion.jobs import create_job
from synapse.knowledge.access import Role, audit
from synapse.knowledge.errors import Conflict, NotFound
from synapse.worker.names import RUN_IMPORT_JOB

router = APIRouter(prefix="/api", tags=["operations"])


class Dashboard(BaseModel):
    """Counts of what this user may read, so two users can see different numbers."""

    documents: int
    documents_by_language: dict[str, int]
    decisions_by_review: dict[str, int]
    decisions_by_status: dict[str, int]  # approved decisions only
    approved_by_rationale: dict[str, int]
    failed_jobs: int
    failed_extractions: int


class Repository(BaseModel):
    id: UUID
    provider: str
    external_id: str
    processing_purpose: str
    documents: int
    last_import: datetime | None


class Job(BaseModel):
    id: UUID
    repository: str
    state: str
    attempts: int
    documents_seen: int
    documents_created: int
    documents_updated: int
    documents_unchanged: int
    documents_skipped: int
    documents_failed: int
    error_code: str | None
    created_at: datetime
    finished_at: datetime | None


class FailedExtraction(BaseModel):
    document_id: UUID
    title: str
    error_code: str | None
    finished_at: datetime


class Failures(BaseModel):
    jobs: list[Job]
    extractions: list[FailedExtraction]


class QueuedJob(BaseModel):
    job_id: UUID


class MemberInfo(BaseModel):
    user_id: UUID
    email: str
    role: Role


class AuditEntry(BaseModel):
    id: int
    actor: str | None  # null: the system
    action: str
    resource_type: str
    resource_id: UUID | None
    occurred_at: datetime


class AuditPage(BaseModel):
    items: list[AuditEntry]
    next_before: int | None


async def _rows(s: AsyncSession, sql: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in (await s.execute(text(sql), params)).mappings()]


async def _counts(s: AsyncSession, sql: str) -> dict[str, int]:
    return {key: count for key, count in await s.execute(text(sql))}


_JOBS = (
    "SELECT j.id, r.external_id AS repository, j.state, j.attempts, j.documents_seen, "
    "j.documents_created, j.documents_updated, j.documents_unchanged, j.documents_skipped, "
    "j.documents_failed, j.error_code, j.created_at, j.finished_at "
    "FROM ingestion_jobs j JOIN repositories r ON r.id = j.repository_id "
)


@router.get("/dashboard")
async def dashboard(caller: Member) -> Dashboard:
    async with caller.session() as s:
        languages = await _counts(
            s, "SELECT language, count(*) FROM source_documents GROUP BY language"
        )
        failures = (
            await s.execute(
                text(
                    "SELECT (SELECT count(*) FROM ingestion_jobs "
                    "        WHERE state IN ('failed','partial')), "
                    "(SELECT count(*) FROM extraction_runs WHERE state = 'failed')"
                )
            )
        ).one()
        return Dashboard(
            documents=sum(languages.values()),
            documents_by_language=languages,
            decisions_by_review=await _counts(
                s, "SELECT review_status, count(*) FROM decisions GROUP BY 1"
            ),
            decisions_by_status=await _counts(
                s, "SELECT status, count(*) FROM decisions "
                "WHERE review_status = 'approved' GROUP BY 1",
            ),
            approved_by_rationale=await _counts(
                s, "SELECT rationale_status, count(*) FROM decisions "
                "WHERE review_status = 'approved' GROUP BY 1",
            ),
            failed_jobs=failures[0],
            failed_extractions=failures[1],
        )  # fmt: skip


@router.get("/repositories")
async def list_repositories(caller: Member) -> list[Repository]:
    async with caller.session() as s:
        rows = await _rows(
            s,
            "SELECT r.id, r.provider, r.external_id, r.processing_purpose, "
            "(SELECT count(*) FROM source_documents d WHERE d.repository_id = r.id) AS documents, "
            "(SELECT max(j.finished_at) FROM ingestion_jobs j WHERE j.repository_id = r.id "
            " AND j.state = 'succeeded') AS last_import FROM repositories r ORDER BY r.external_id",
        )
    return [Repository(**r) for r in rows]


@router.post("/repositories/{repository_id}/imports", status_code=202)
async def start_import(repository_id: UUID, caller: Admin, svc: ServicesDep) -> QueuedJob:
    async with caller.session() as s:
        known = await s.execute(
            text("SELECT 1 FROM repositories WHERE id = :r"), {"r": repository_id}
        )
        if known.scalar_one_or_none() is None:
            raise NotFound
        await audit(s, "import.requested", "repository", repository_id)
    job_id = await create_job(caller.org_id, repository_id, f"manual:{uuid4()}", role="app")
    svc.enqueue(RUN_IMPORT_JOB, str(caller.org_id), str(job_id))
    return QueuedJob(job_id=job_id)


@router.get("/jobs")
async def list_jobs(caller: Member) -> list[Job]:
    async with caller.session() as s:
        rows = await _rows(s, _JOBS + "ORDER BY j.created_at DESC, j.id LIMIT 20")
    return [Job(**r) for r in rows]


@router.get("/failures")
async def list_failures(caller: Admin) -> Failures:
    """Work that has stopped and needs a person."""
    async with caller.session() as s:
        jobs = await _rows(
            s, _JOBS + "WHERE j.state IN ('failed','partial') ORDER BY j.created_at DESC LIMIT 50"
        )
        extractions = await _rows(
            s,
            "SELECT x.document_id, d.title, x.error_code, x.finished_at FROM extraction_runs x "
            "JOIN source_documents d ON d.id = x.document_id WHERE x.state = 'failed' "
            "ORDER BY x.finished_at DESC LIMIT 50",
        )
    return Failures(jobs=[Job(**j) for j in jobs],
                    extractions=[FailedExtraction(**x) for x in extractions])  # fmt: skip


@router.post("/jobs/{job_id}/retry", status_code=202)
async def retry_job(job_id: UUID, caller: Admin, svc: ServicesDep) -> QueuedJob:
    async with caller.session() as s:
        state = (
            await s.execute(text("SELECT state FROM ingestion_jobs WHERE id = :j"), {"j": job_id})
        ).scalar_one_or_none()
        if state is None:
            raise NotFound
        claimed = await s.execute(
            text(
                "UPDATE ingestion_jobs SET state = 'queued', attempts = 0, error_code = NULL, "
                "heartbeat_at = now(), finished_at = NULL "
                "WHERE id = :j AND state IN ('failed','partial') RETURNING 1"
            ),
            {"j": job_id},
        )
        if claimed.scalar_one_or_none() is None:
            raise Conflict("job_not_failed")
        await audit(s, "import.retried", "job", job_id)
    svc.enqueue(RUN_IMPORT_JOB, str(caller.org_id), str(job_id))
    return QueuedJob(job_id=job_id)


@router.get("/members")
async def list_members(caller: Admin) -> list[MemberInfo]:
    async with caller.session() as s:
        rows = await _rows(
            s,
            "SELECT m.user_id, u.email, m.role FROM memberships m JOIN users u ON u.id = m.user_id "
            "WHERE m.organization_id = app_org() ORDER BY u.email",
        )
    return [MemberInfo(**r) for r in rows]


@router.get("/audit")
async def list_audit(
    caller: Admin,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditPage:
    async with caller.session() as s:
        rows = await _rows(
            s,
            "SELECT a.id, u.email AS actor, a.action, a.resource_type, a.resource_id, "
            "a.occurred_at FROM audit_logs a LEFT JOIN users u ON u.id = a.actor_id "
            "WHERE CAST(:b AS bigint) IS NULL OR a.id < :b ORDER BY a.id DESC LIMIT :n",
            b=before,
            n=limit,
        )
    items = [AuditEntry(**r) for r in rows]
    return AuditPage(items=items, next_before=items[-1].id if len(items) == limit else None)
