"""Extracts the decisions of one document.

    read the text ──► ask the model ──► keep what can be proved ──► store
     (transaction)    (no transaction)    (`accept`, pure code)     (transaction)

The model gets the text of one document and nothing else. It has no tools, and this code
reads nothing on its behalf, so an instruction hidden in a document has nothing to act on.
"""

import math
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.config import Settings
from synapse.db.session import tenant_session
from synapse.domain.decisions import RELATIONSHIP_FOR
from synapse.domain.spans import Span
from synapse.extraction.accept import Acceptance, AcceptedDecision, AcceptedEntity, accept
from synapse.extraction.prompts import SYSTEM
from synapse.extraction.references import resolve_references
from synapse.extraction.schemas import Extraction
from synapse.llm.base import (
    LLMClient,
    LLMError,
    ProviderUnavailable,
    estimate_tokens,
    extractor_version,
)
from synapse.llm.factory import build_client
from synapse.observability.logging import get_logger
from synapse.observability.metrics import EXTRACTED
from synapse.text.markdown import parse_blocks

log = get_logger(__name__)

MAX_OUTPUT_TOKENS = 8000
PROMPT_OVERHEAD_TOKENS = 1500  # the prompt and the schema


@dataclass
class ExtractionReport:
    accepted: int = 0
    rejected_no_evidence: int = 0
    failed: int = 0  # 1 if the document could not be extracted
    duplicates: int = 0  # already covered by a reviewed decision
    skipped: str | None = None  # why nothing had to be done
    error_code: str | None = None
    decision_ids: list[UUID] = field(default_factory=list)


def segments(raw: str, max_tokens: int) -> Iterator[Span]:
    """The document in parts that fit the model: whole if possible, else cut at headings,
    else between paragraphs, and only inside a paragraph that is too long by itself."""
    if estimate_tokens(raw) <= max_tokens:
        if raw.strip():
            yield Span(0, len(raw))
        return
    blocks = parse_blocks(raw)
    start, end, last_heading = 0, 0, 0
    for block in blocks:
        if estimate_tokens(raw[start : block.end]) > max_tokens and end > start:
            cut = last_heading if last_heading > start else end
            yield from _hard_split(raw, Span(start, cut), max_tokens)
            start = cut
        if block.kind == "heading":
            last_heading = block.start
        end = block.end
    if raw[start:].strip():
        yield from _hard_split(raw, Span(start, len(raw)), max_tokens)


def _hard_split(raw: str, span: Span, max_tokens: int) -> Iterator[Span]:
    size = estimate_tokens(raw[span.start : span.end])
    if size <= max_tokens:
        yield span
        return
    step = max(1, math.floor(len(span) * max_tokens / size * 0.8))
    for at in range(span.start, span.end, step):
        yield from _hard_split(raw, Span(at, min(at + step, span.end)), max_tokens)


def _overlaps(a: tuple[Span, ...], b: tuple[Span, ...]) -> bool:
    return any(x.start < y.end and y.start < x.end for x in a for y in b)


async def extract(
    org_id: UUID,
    document_id: UUID,
    *,
    client: LLMClient | None = None,
    settings: Settings | None = None,
) -> ExtractionReport:
    """Raises ProviderUnavailable when trying again later may work. Everything else that goes
    wrong is recorded in `extraction_runs` and reported."""
    async with tenant_session(org_id, None, "worker") as s:
        document = (
            await s.execute(
                text("SELECT raw_content, checksum FROM source_documents WHERE id = :d"),
                {"d": document_id},
            )
        ).one_or_none()
        allowed: bool = (
            await s.execute(text("SELECT allow_training_providers FROM organizations"))
        ).scalar_one()
        previous = (
            await s.execute(
                text(
                    "SELECT checksum, extractor_version FROM extraction_runs "
                    "WHERE document_id = :d AND state = 'succeeded'"
                ),
                {"d": document_id},
            )
        ).one_or_none()
    if document is None:
        return ExtractionReport(skipped="document_deleted")
    if client is None:
        client = build_client(settings or Settings(), allow_training=allowed)
    if client is None:
        return ExtractionReport(skipped="no_provider")
    version = extractor_version(client.model, SYSTEM, Extraction)
    if previous is not None and tuple(previous) == (document.checksum, version):
        return ExtractionReport(skipped="unchanged")

    raw: str = document.raw_content
    max_output = min(MAX_OUTPUT_TOKENS, client.context_window // 4)
    budget = client.context_window - 2 * max_output - PROMPT_OVERHEAD_TOKENS  # room to repair
    found = Acceptance()
    calls = 0
    try:
        for window in segments(raw, max(200, budget)):
            calls += 1
            answer = await client.structured(
                system=SYSTEM,
                data=raw[window.start : window.end],
                schema=Extraction,
                max_tokens=max_output,
            )
            part = accept(raw, window, answer.value.decisions)
            found.rejected_no_evidence += part.rejected_no_evidence
            for decision in part.decisions:
                if not any(_overlaps(decision.evidence, d.evidence) for d in found.decisions):
                    found.decisions.append(decision)
    except ProviderUnavailable:
        raise
    except LLMError as exc:
        await record_failure(org_id, document_id, document.checksum, version, exc.code)
        return ExtractionReport(failed=1, error_code=exc.code)

    report = await _store(org_id, document_id, document.checksum, version, found)
    for result, count in (
        ("accepted", report.accepted),
        ("rejected_no_evidence", report.rejected_no_evidence),
        ("duplicate", report.duplicates),
    ):
        EXTRACTED.labels(result).inc(count)
    log.info(
        "document_extracted",
        document_id=str(document_id),
        llm_calls=calls,
        accepted=report.accepted,
        rejected_no_evidence=report.rejected_no_evidence,
        duplicates=report.duplicates,
        skipped=report.skipped,
    )
    return report


_RUN = text(
    "INSERT INTO extraction_runs (organization_id, document_id, checksum, extractor_version, "
    "state, accepted, rejected_no_evidence, duplicates, error_code) "
    "VALUES (:o, :d, :sum, :v, :state, :acc, :rej, :dup, :err) "
    "ON CONFLICT (document_id) DO UPDATE SET checksum = excluded.checksum, "
    "extractor_version = excluded.extractor_version, state = excluded.state, "
    "accepted = excluded.accepted, rejected_no_evidence = excluded.rejected_no_evidence, "
    "duplicates = excluded.duplicates, error_code = excluded.error_code, finished_at = now()"
)


async def record_failure(
    org_id: UUID, document_id: UUID, checksum: str, version: str, code: str
) -> None:
    log.warning("extraction_failed", document_id=str(document_id), error=code)
    async with tenant_session(org_id, None, "worker") as s:
        exists = await s.execute(
            text("SELECT 1 FROM source_documents WHERE id = :d FOR SHARE"), {"d": document_id}
        )
        if exists.scalar_one_or_none() is not None:
            await s.execute(
                _RUN,
                {"o": org_id, "d": document_id, "sum": checksum, "v": version, "state": "failed",
                 "acc": 0, "rej": 0, "dup": 0, "err": code},
            )  # fmt: skip


async def _store(
    org_id: UUID, document_id: UUID, checksum: str, version: str, found: Acceptance
) -> ExtractionReport:
    report = ExtractionReport(rejected_no_evidence=found.rejected_no_evidence)
    async with tenant_session(org_id, None, "worker") as s:
        document = (
            await s.execute(
                text(
                    "SELECT checksum, raw_content, repository_id FROM source_documents "
                    "WHERE id = :d FOR UPDATE"
                ),
                {"d": document_id},
            )
        ).one_or_none()
        if document is None or document.checksum != checksum:
            # Deleted or edited while the model was reading. An edit queued its own extraction.
            return ExtractionReport(skipped="document_changed")
        await s.execute(text("SELECT lock_graph(:o)"), {"o": org_id})
        done = await s.execute(
            text(
                "SELECT 1 FROM extraction_runs WHERE document_id = :d AND checksum = :sum "
                "AND extractor_version = :v AND state = 'succeeded'"
            ),
            {"d": document_id, "sum": checksum, "v": version},
        )
        if done.scalar_one_or_none() is not None:  # another worker was faster
            return ExtractionReport(skipped="unchanged")

        reviewed = await _replace_pending(s, document_id)
        for decision in found.decisions:
            if any(_overlaps(decision.evidence, spans) for spans in reviewed):
                report.duplicates += 1
                continue
            report.decision_ids.append(
                await _insert(s, org_id, document_id, document.raw_content, version, decision)
            )
        report.accepted = len(report.decision_ids)
        await s.execute(
            _RUN,
            {"o": org_id, "d": document_id, "sum": checksum, "v": version, "state": "succeeded",
             "acc": report.accepted, "rej": report.rejected_no_evidence,
             "dup": report.duplicates, "err": None},
        )  # fmt: skip
        await resolve_references(s, org_id, document.repository_id)
    return report


async def _replace_pending(s: AsyncSession, document_id: UUID) -> list[tuple[Span, ...]]:
    """Delete pending decisions that rest on this document alone. Return, for each decision
    that stays (reviewed, or shared with another document), its own evidence here."""
    await s.execute(
        text(
            "DELETE FROM graph_nodes WHERE id IN ("
            " SELECT d.id FROM decisions d JOIN decision_evidence e ON e.decision_id = d.id"
            " WHERE d.review_status = 'pending' GROUP BY d.id"
            " HAVING bool_and(e.document_id = :d))"
        ),
        {"d": document_id},
    )
    rows = await s.execute(
        text(
            "SELECT decision_id, start_offset, end_offset FROM decision_evidence "
            "WHERE document_id = :d AND statement_id IS NULL AND purpose = 'decision'"
        ),
        {"d": document_id},
    )
    spans: dict[UUID, list[Span]] = {}
    for decision_id, start, end in rows:
        spans.setdefault(decision_id, []).append(Span(start, end))
    return [tuple(v) for v in spans.values()]


async def _insert(
    s: AsyncSession, org_id: UUID, document_id: UUID, raw: str, version: str, d: AcceptedDecision
) -> UUID:
    decision_id = uuid.uuid4()
    await s.execute(
        text(
            "INSERT INTO graph_nodes (id, organization_id, node_type) VALUES (:x, :o, 'decision')"
        ),
        {"x": decision_id, "o": org_id},
    )
    await s.execute(
        text(
            "INSERT INTO decisions (id, organization_id, title, chosen_option, status, "
            "rationale_status, confidence, decision_date, extractor_version) "
            "VALUES (:x, :o, :title, :option, :status, :rationale, :confidence, :date, :v)"
        ),
        {"x": decision_id, "o": org_id, "title": d.title, "option": d.chosen_option,
         "status": d.status, "rationale": d.rationale_status, "confidence": d.confidence,
         "date": d.decision_date, "v": version},
    )  # fmt: skip

    evidence: list[tuple[UUID | None, Span, str]] = [
        *((None, span, "decision") for span in d.evidence),
        *((None, span, "reference") for span in d.reference_evidence),
    ]
    for statement in d.statements:
        statement_id = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO decision_statements (id, organization_id, decision_id, kind, body, "
                "provenance) VALUES (:s, :o, :x, :kind, :body, :provenance)"
            ),
            {"s": statement_id, "o": org_id, "x": decision_id, "kind": statement.kind,
             "body": statement.body, "provenance": statement.provenance},
        )  # fmt: skip
        evidence += [(statement_id, span, "decision") for span in statement.evidence]
    await s.execute(
        text(
            "INSERT INTO decision_evidence (organization_id, decision_id, statement_id, "
            "document_id, start_offset, end_offset, quote, purpose) "
            "VALUES (:o, :x, :s, :d, :a, :b, :q, :p)"
        ),
        [
            {"o": org_id, "x": decision_id, "s": statement_id, "d": document_id, "a": span.start,
             "b": span.end, "p": purpose,
             "q": raw[span.start : span.end]}  # stored text, not the model's copy
            for statement_id, span, purpose in evidence
        ],
    )  # fmt: skip

    for entity in d.entities:
        entity_id = await _entity(s, org_id, entity)
        await s.execute(
            text(
                "INSERT INTO relationships (organization_id, source_node_id, target_node_id, "
                "relationship_type, provenance) VALUES (:o, :x, :e, :type, :provenance) "
                "ON CONFLICT DO NOTHING"
            ),
            {"o": org_id, "x": decision_id, "e": entity_id,
             "type": RELATIONSHIP_FOR[entity.type], "provenance": entity.provenance},
        )  # fmt: skip
    references = [
        {"o": org_id, "x": decision_id, "direction": direction, "r": reference}
        for direction, names in (("supersedes", d.supersedes), ("superseded_by", d.superseded_by))
        for reference in names
    ]
    if references:
        await s.execute(
            text(
                "INSERT INTO decision_references (organization_id, decision_id, direction, "
                "reference) VALUES (:o, :x, :direction, :r)"
            ),
            references,
        )
    return decision_id


async def _entity(s: AsyncSession, org_id: UUID, entity: AcceptedEntity) -> UUID:
    """Find or create. The caller holds the graph lock, so there is no race."""
    found: UUID | None = (
        await s.execute(
            text("SELECT id FROM entities WHERE entity_type = :t AND normalized_name = :n"),
            {"t": entity.type, "n": entity.normalized_name},
        )
    ).scalar_one_or_none()
    if found is not None:
        return found
    entity_id = uuid.uuid4()
    await s.execute(
        text("INSERT INTO graph_nodes (id, organization_id, node_type) VALUES (:e, :o, :t)"),
        {"e": entity_id, "o": org_id, "t": entity.type},
    )
    await s.execute(
        text(
            "INSERT INTO entities (id, organization_id, name, normalized_name, entity_type) "
            "VALUES (:e, :o, :name, :n, :t)"
        ),
        {"e": entity_id, "o": org_id, "name": entity.name, "n": entity.normalized_name,
         "t": entity.type},
    )  # fmt: skip
    return entity_id
