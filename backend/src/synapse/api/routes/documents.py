"""Source documents: list, read, delete."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from synapse.api.context import Admin, Member, ServicesDep
from synapse.knowledge.access import audit
from synapse.knowledge.deletion import delete_document
from synapse.knowledge.errors import NotFound
from synapse.worker.names import EXTRACT_DOCUMENT, PURGE_LLM_CACHE

router = APIRouter(prefix="/api/documents", tags=["documents"])


class Document(BaseModel):
    id: UUID
    title: str
    source_type: str
    language: str
    visibility: str
    url: str
    repository: str
    ingested_at: datetime
    decisions: int


class DocumentPage(BaseModel):
    items: list[Document]
    total: int


class DocumentText(Document):
    content: str


_COLUMNS = (
    "d.id, d.title, d.source_type, d.language, d.visibility, d.url, r.external_id AS repository, "
    "d.ingested_at, (SELECT count(DISTINCT e.decision_id) FROM decision_evidence e "
    " WHERE e.document_id = d.id) AS decisions"
)
_FROM = "FROM source_documents d JOIN repositories r ON r.id = d.repository_id"


@router.get("")
async def list_documents(
    caller: Member,
    q: Annotated[str, Query(max_length=200)] = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DocumentPage:
    where = "WHERE position(lower(normalize(:q, NFKC)) IN lower(normalize(d.title, NFKC))) > 0"
    async with caller.session() as s:
        rows = await s.execute(
            text(
                f"SELECT {_COLUMNS} {_FROM} {where} "
                "ORDER BY d.title, d.id LIMIT :limit OFFSET :offset"
            ),
            {"q": q.strip(), "limit": limit, "offset": offset},
        )
        items = [Document(**row) for row in rows.mappings()]
        total = await s.execute(
            text(f"SELECT count(*) {_FROM} {where}"),
            {"q": q.strip()},
        )
        return DocumentPage(items=items, total=total.scalar_one())


@router.get("/{document_id}")
async def get_document(document_id: UUID, caller: Member) -> DocumentText:
    async with caller.session() as s:
        row = (
            (
                await s.execute(
                    text(f"SELECT {_COLUMNS}, d.raw_content AS content {_FROM} WHERE d.id = :d"),
                    {"d": document_id},
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise NotFound
        await audit(s, "document.read", "document", document_id)
    return DocumentText(**row)


@router.delete("/{document_id}", status_code=204)
async def delete(document_id: UUID, caller: Admin, svc: ServicesDep) -> None:
    """Also deletes every decision derived from it. It does not return with the next sync."""
    async with caller.session() as s:
        await delete_document(s, document_id)
    svc.enqueue(PURGE_LLM_CACHE)


@router.post("/{document_id}/extraction", status_code=202)
async def extract_again(document_id: UUID, caller: Admin, svc: ServicesDep) -> None:
    async with caller.session() as s:
        found = await s.execute(
            text("SELECT 1 FROM source_documents WHERE id = :d"), {"d": document_id}
        )
        if found.scalar_one_or_none() is None:
            raise NotFound
        await audit(s, "extraction.requested", "document", document_id)
    svc.enqueue(EXTRACT_DOCUMENT, str(caller.org_id), str(document_id))
