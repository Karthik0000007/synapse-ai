"""Import one SourceItem into the tenant's store, idempotently.

Runs inside a `tenant_session` (worker role), and the caller's transaction covers exactly
one document. Outcomes:
- created:   a new document, chunked and indexed;
- skipped:   deleted here on purpose (a tombstone exists), so it does not come back;
- unchanged: same checksum and metadata, so nothing is written;
- updated:   new content or metadata. When the content changed, the document is re-chunked
  and every evidence quote is re-anchored: a quote still present exactly once gets new
  offsets; otherwise its decision is deleted, an audit row is written and extraction is
  queued again.

Two workers importing the same new item: the second INSERT ... ON CONFLICT waits for the
first transaction, then finds the row and reports `unchanged`.
"""

import hashlib
import uuid
from collections import Counter
from collections.abc import Callable
from typing import Literal
from uuid import UUID

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from synapse.config import Settings
from synapse.ingestion.chunking import chunk_markdown
from synapse.ingestion.connector import SourceItem
from synapse.ingestion.redaction import organization_key, prepare_content, redact
from synapse.knowledge.deletion import is_deleted
from synapse.observability.logging import get_logger
from synapse.text.context import with_context
from synapse.text.language import detect_language
from synapse.text.terms import search_terms

ImportOutcome = Literal["created", "updated", "unchanged", "skipped"]
EnqueueExtraction = Callable[[UUID], None]

log = get_logger(__name__)


def _occurrences(haystack: str, needle: str) -> list[int]:
    """Start positions of `needle`, overlapping ones included."""
    positions: list[int] = []
    start = haystack.find(needle)
    while start != -1:
        positions.append(start)
        start = haystack.find(needle, start + 1)
    return positions


def _after_commit(session: AsyncSession, callback: Callable[[], None]) -> None:
    """Run `callback` only once the document's transaction has committed."""

    def fire(_: Session) -> None:
        # The document is already committed. If queueing fails (e.g. Redis is down), log it
        # rather than reporting a stored document as failed; extraction can be re-queued.
        try:
            callback()
        except Exception as exc:
            log.error("extraction_enqueue_failed", error=type(exc).__name__)

    event.listen(session.sync_session, "after_commit", fire, once=True)


async def _write_chunks(
    session: AsyncSession, org_id: UUID, doc_id: UUID, title: str, content: str
) -> int:
    await session.execute(text("DELETE FROM document_chunks WHERE document_id = :d"), {"d": doc_id})
    chunk_rows: list[dict[str, object]] = []
    posting_rows: list[dict[str, object]] = []
    for chunk in chunk_markdown(content):
        chunk_id = uuid.uuid4()
        terms = search_terms(with_context(title, chunk.heading_path, chunk.content))
        chunk_rows.append(
            {
                "id": chunk_id, "o": org_id, "d": doc_id, "ordinal": chunk.ordinal,
                "heading_path": chunk.heading_path, "start": chunk.start_offset,
                "end": chunk.end_offset, "content": chunk.content, "n": len(terms),
            }
        )  # fmt: skip
        posting_rows.extend(
            {"o": org_id, "c": chunk_id, "term": term, "tf": tf}
            for term, tf in Counter(terms).items()
        )
    if chunk_rows:
        await session.execute(
            text(
                "INSERT INTO document_chunks (id, organization_id, document_id, ordinal, "
                "heading_path, start_offset, end_offset, content, token_count) VALUES "
                "(:id, :o, :d, :ordinal, :heading_path, :start, :end, :content, :n)"
            ),
            chunk_rows,
        )
    if posting_rows:
        await session.execute(
            text(
                "INSERT INTO term_postings (organization_id, chunk_id, term, tf) "
                "VALUES (:o, :c, :term, :tf)"
            ),
            posting_rows,
        )
    return len(chunk_rows)


async def _reanchor(session: AsyncSession, org_id: UUID, doc_id: UUID, content: str) -> set[UUID]:
    """Move evidence offsets to the new text. Returns the decisions that had to be removed."""
    rows = (
        await session.execute(
            text("SELECT id, decision_id, quote FROM decision_evidence WHERE document_id = :d"),
            {"d": doc_id},
        )
    ).all()
    invalid: set[UUID] = set()
    moves: list[dict[str, object]] = []
    for evidence_id, decision_id, quote in rows:
        positions = _occurrences(content, quote)
        if len(positions) == 1:
            moves.append({"id": evidence_id, "s": positions[0], "e": positions[0] + len(quote)})
        else:  # gone, or now ambiguous: both count as removed
            invalid.add(decision_id)
    if moves:
        await session.execute(
            text("UPDATE decision_evidence SET start_offset = :s, end_offset = :e WHERE id = :id"),
            moves,
        )
    for decision_id in invalid:
        await session.execute(text("DELETE FROM graph_nodes WHERE id = :x"), {"x": decision_id})
        await session.execute(
            text(
                "INSERT INTO audit_logs (organization_id, actor_id, action, resource_type, "
                "resource_id) VALUES (:o, NULL, 'decision.invalidated', 'decision', :x)"
            ),
            {"o": org_id, "x": decision_id},
        )
    return invalid


async def import_item(
    session: AsyncSession,
    repo_id: UUID,
    item: SourceItem,
    *,
    enqueue_extraction: EnqueueExtraction,
    settings: Settings | None = None,
) -> ImportOutcome:
    org_id: UUID | None = (await session.execute(text("SELECT app_org()"))).scalar_one()
    if org_id is None:
        raise RuntimeError("import_item must run inside a tenant_session")
    if await is_deleted(session, repo_id, item.external_key):
        return "skipped"
    settings = settings or Settings()
    key = organization_key(settings.redaction_secret.get_secret_value(), org_id)

    content = prepare_content(item.content, key)
    title = redact(item.title, key).replace("\r\n", "\n")
    checksum = hashlib.sha256(content.encode()).hexdigest()
    fields = {
        "o": org_id, "r": repo_id, "k": item.external_key, "type": item.source_type,
        "url": item.url, "title": title, "raw": content, "sum": checksum,
        "lang": detect_language(content), "vis": item.visibility, "upd": item.updated_at,
    }  # fmt: skip

    created = (
        await session.execute(
            text(
                "INSERT INTO source_documents (organization_id, repository_id, external_key, "
                "source_type, url, title, raw_content, checksum, language, visibility, "
                "source_updated_at) VALUES (:o, :r, :k, :type, :url, :title, :raw, :sum, "
                ":lang, :vis, :upd) "
                "ON CONFLICT (organization_id, repository_id, external_key) DO NOTHING "
                "RETURNING id"
            ),
            fields,
        )
    ).scalar_one_or_none()
    if created is not None:
        chunks = await _write_chunks(session, org_id, created, title, content)
        _after_commit(session, lambda: enqueue_extraction(created))
        log.info("document_imported", document_id=str(created), outcome="created", chunks=chunks)
        return "created"

    existing = (
        await session.execute(
            text(
                "SELECT id, checksum, title, url, source_type, visibility FROM source_documents "
                "WHERE organization_id = :o AND repository_id = :r AND external_key = :k "
                "FOR UPDATE"
            ),
            fields,
        )
    ).one()
    doc_id: UUID = existing.id
    content_changed = existing.checksum != checksum
    stored = (existing.title, existing.url, existing.source_type, existing.visibility)
    metadata_changed = stored != (title, item.url, item.source_type, item.visibility)
    if not content_changed and not metadata_changed:
        return "unchanged"

    await session.execute(
        text(
            "UPDATE source_documents SET source_type = :type, url = :url, title = :title, "
            "raw_content = :raw, checksum = :sum, language = :lang, visibility = :vis, "
            "source_updated_at = :upd, ingested_at = now() WHERE id = :id"
        ),
        {**fields, "id": doc_id},
    )
    invalidated: set[UUID] = set()
    if content_changed or existing.title != title:  # the title is searchable in every chunk
        await _write_chunks(session, org_id, doc_id, title, content)
    if content_changed:
        invalidated = await _reanchor(session, org_id, doc_id, content)
        _after_commit(session, lambda: enqueue_extraction(doc_id))
    log.info(
        "document_imported",
        document_id=str(doc_id),
        outcome="updated",
        content_changed=content_changed,
        decisions_invalidated=len(invalidated),
    )
    return "updated"


async def reindex(session: AsyncSession) -> int:
    """Writes the chunks and search terms of every document again, after a change to chunking
    or to `search_terms`. Texts and decisions stay as they are. Embeddings have to be computed
    again afterwards."""
    documents = await session.execute(
        text("SELECT id, organization_id, title, raw_content FROM source_documents ORDER BY id")
    )
    count = 0
    for doc_id, org_id, title, content in documents.all():
        await _write_chunks(session, org_id, doc_id, title, content)
        count += 1
    return count
