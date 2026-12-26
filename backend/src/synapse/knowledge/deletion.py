"""Deleting documents, on request and when the retention period ends (ADR-0010).

A document takes everything derived from it along: chunks, index, embeddings, and every
decision with evidence in it, even if that decision also rests on other documents. The
database does this with cascades and a trigger, so no caller can forget a table.
"""

import hashlib
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.db.session import get_engine, tenant_session
from synapse.knowledge.access import audit, require_role
from synapse.knowledge.errors import NotFound
from synapse.observability.logging import get_logger

log = get_logger(__name__)


def key_hash(repository_id: UUID, external_key: str) -> str:
    return hashlib.sha256(f"{repository_id}:{external_key}".encode()).hexdigest()


async def _remember(session: AsyncSession, repository_id: UUID, external_key: str) -> None:
    await session.execute(
        text(
            "INSERT INTO document_tombstones (organization_id, repository_id, key_hash) "
            "VALUES (app_org(), :r, :h) ON CONFLICT DO NOTHING"
        ),
        {"r": repository_id, "h": key_hash(repository_id, external_key)},
    )


async def is_deleted(session: AsyncSession, repository_id: UUID, external_key: str) -> bool:
    found = await session.execute(
        text("SELECT 1 FROM document_tombstones WHERE repository_id = :r AND key_hash = :h"),
        {"r": repository_id, "h": key_hash(repository_id, external_key)},
    )
    return found.scalar_one_or_none() is not None


async def delete_document(session: AsyncSession, document_id: UUID) -> None:
    """On request of an admin. A document that the admin cannot read counts as not found."""
    await require_role(session, "admin")
    row = (
        await session.execute(
            text(
                "DELETE FROM source_documents WHERE id = :d RETURNING repository_id, external_key"
            ),
            {"d": document_id},
        )
    ).one_or_none()
    if row is None:
        raise NotFound
    await _remember(session, row.repository_id, row.external_key)
    await audit(session, "document.deleted", "document", document_id)


async def delete_expired(session: AsyncSession, before: datetime) -> int:
    """Delete the organisation's documents that were last imported before this time."""
    rows = (
        await session.execute(
            text(
                "DELETE FROM source_documents WHERE ingested_at < :t "
                "RETURNING id, repository_id, external_key"
            ),
            {"t": before},
        )
    ).all()
    for document_id, repository_id, external_key in rows:
        await _remember(session, repository_id, external_key)
        await audit(session, "document.expired", "document", document_id)
    return len(rows)


async def organizations() -> list[tuple[UUID, int | None]]:
    """Every organisation and its retention period, for scheduled jobs (worker role only)."""
    async with get_engine("worker").connect() as conn:
        rows = await conn.execute(
            text("SELECT id, retention_days FROM maintenance_organizations()")
        )
        return [(row.id, row.retention_days) for row in rows]


async def retention_sweep(now: datetime) -> int:
    deleted = 0
    for org_id, days in await organizations():
        if days is not None:
            async with tenant_session(org_id, None, "worker") as s:
                count = await delete_expired(s, now - timedelta(days=days))
            deleted += count
            if count:
                log.info("documents_expired", organization_id=str(org_id), count=count)
    return deleted
