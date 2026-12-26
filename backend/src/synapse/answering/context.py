"""Builds the numbered evidence for one question.

It runs in the asking user's own database session, so access control has been applied before
any text can reach a prompt. Only approved decisions are used, and the passages found by the
search, which are the documents' own words.
"""

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from synapse.answering.types import Evidence
from synapse.domain.decisions import Provenance
from synapse.knowledge.decisions import DecisionDetail, Passage, get_decision
from synapse.knowledge.graph import chain
from synapse.llm.base import estimate_tokens
from synapse.retrieval.pipeline import Retrieved

MAX_DECISIONS = 8


async def build_evidence(
    session: AsyncSession, retrieved: Retrieved, *, max_tokens: int
) -> list[Evidence]:
    """Decisions first, in the order they were found, then the passages. Whatever does not fit
    is left out whole, never cut."""
    items: list[Evidence] = []
    used = 0

    def add(evidence: Evidence) -> None:
        nonlocal used
        cost = estimate_tokens(evidence.text + evidence.quote) + 60
        if used + cost > max_tokens:
            return
        used += cost
        items.append(replace(evidence, evidence_id=f"E{len(items) + 1}"))

    for found in retrieved.decisions[:MAX_DECISIONS]:
        detail = await get_decision(session, found.decision_id)
        newest = (await chain(session, found.decision_id, "newer"))[-1:]
        for evidence in _of_decision(detail, newest):
            add(evidence)
    for chunk in retrieved.chunks:
        add(
            Evidence(
                evidence_id="",
                provenance="explicit",
                text=chunk.content,
                document_id=chunk.document_id,
                document_title=chunk.document_title,
                source_url=chunk.source_url,
                before="",
                quote=chunk.content,
                after="",
            )
        )
    return items


def _of_decision(detail: DecisionDetail, newest: Sequence[UUID]) -> list[Evidence]:
    d = detail.decision
    title = f"{d.title}: {d.chosen_option}" if d.chosen_option else d.title
    rows: list[tuple[str, Provenance, str | None, Passage]] = [
        (title, "explicit", None, p) for p in detail.evidence[:1]
    ]
    for s in detail.statements:
        provenance: Provenance = "explicit" if s.provenance == "explicit" else "inferred"
        # An inferred statement without a passage of its own is shown next to the decision's.
        rows += [(s.body, provenance, s.kind, p) for p in (s.evidence or detail.evidence)[:1]]
    return [
        Evidence(
            evidence_id="",
            provenance=provenance,
            text=body,
            document_id=p.document_id,
            document_title=p.document_title,
            source_url=p.source_url,
            before=p.before,
            quote=p.quote,
            after=p.after,
            decision_id=d.id,
            decision_title=d.title,
            decision_status=d.status,
            statement_kind=kind,
            replaced_by=tuple(newest),
        )
        for body, provenance, kind, p in rows
    ]
