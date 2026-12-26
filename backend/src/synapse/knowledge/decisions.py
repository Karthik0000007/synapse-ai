"""Reading decisions. Row-level security has already removed what the user may not see."""

from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.knowledge.errors import NotFound

CONTEXT_CHARS = 160


@dataclass(frozen=True, slots=True)
class Passage:
    """A quote with its surroundings, already cut into pieces. A browser counts UTF-16 units
    and Python counts code points, so it must never slice the text itself."""

    evidence_id: UUID
    document_id: UUID
    document_title: str
    source_url: str
    before: str
    quote: str
    after: str
    purpose: Literal["decision", "reference"]


@dataclass(frozen=True, slots=True)
class Statement:
    id: UUID
    kind: str
    body: str
    provenance: str
    evidence: list[Passage]


@dataclass(frozen=True, slots=True)
class DecisionSummary:
    id: UUID
    title: str
    chosen_option: str | None
    status: str
    rationale_status: str
    review_status: str
    confidence: float  # extraction confidence, not the probability of being true
    decision_date: date | None
    row_version: int


@dataclass(frozen=True, slots=True)
class Edge:
    id: UUID
    type: str
    provenance: str
    review_status: str
    outgoing: bool
    node_id: UUID
    node_type: str
    label: str
    row_version: int | None  # decisions only


@dataclass(frozen=True, slots=True)
class DecisionDetail:
    decision: DecisionSummary
    evidence: list[Passage]
    statements: list[Statement]
    edges: list[Edge]


_SUMMARY = (
    "d.id, d.title, d.chosen_option, d.status, d.rationale_status, d.review_status, "
    "d.confidence, d.decision_date, d.row_version"
)


def _like(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def list_decisions(
    session: AsyncSession,
    *,
    review_status: str | None = None,
    status: str | None = None,
    query: str | None = None,
    repository_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[DecisionSummary], int]:
    where = ["true"]
    params: dict[str, Any] = {"limit": limit, "offset": offset}
    if review_status:
        where.append("d.review_status = :review")
        params["review"] = review_status
    if status:
        where.append("d.status = :status")
        params["status"] = status
    if query and query.strip():
        where.append(
            "(normalize(d.title, NFKC) ILIKE normalize(:q, NFKC) "
            "OR normalize(coalesce(d.chosen_option, ''), NFKC) ILIKE normalize(:q, NFKC))"
        )
        params["q"] = _like(query.strip())
    if repository_id:
        where.append(
            "EXISTS (SELECT 1 FROM decision_evidence e JOIN source_documents s "
            "ON s.id = e.document_id WHERE e.decision_id = d.id AND s.repository_id = :repo)"
        )
        params["repo"] = repository_id
    condition = " AND ".join(where)
    rows = await session.execute(
        text(
            f"SELECT {_SUMMARY} FROM decisions d WHERE {condition} "  # noqa: S608 (constants)
            "ORDER BY d.decision_date DESC NULLS LAST, d.title, d.id LIMIT :limit OFFSET :offset"
        ),
        params,
    )
    found = [DecisionSummary(*row) for row in rows]
    total: int = (
        await session.execute(
            text(f"SELECT count(*) FROM decisions d WHERE {condition}"),  # noqa: S608
            {k: v for k, v in params.items() if k not in ("limit", "offset")},
        )
    ).scalar_one()
    return found, total


async def get_summary(session: AsyncSession, decision_id: UUID) -> DecisionSummary:
    row = (
        await session.execute(
            text(f"SELECT {_SUMMARY} FROM decisions d WHERE d.id = :x"),  # noqa: S608
            {"x": decision_id},
        )
    ).one_or_none()
    if row is None:
        raise NotFound
    return DecisionSummary(*row)


async def passages(
    session: AsyncSession, decision_ids: list[UUID]
) -> list[tuple[UUID, UUID | None, Passage]]:
    """(decision, statement, passage) for every evidence row. What states a decision comes
    before what only mentions the decision it replaces; otherwise in document order."""
    rows = await session.execute(
        text(
            "SELECT e.decision_id, e.statement_id, e.id, s.id, s.title, s.url, "
            "substring(s.raw_content from greatest(1, e.start_offset + 1 - :n) "
            "  for least(e.start_offset, :n)), "
            "e.quote, substring(s.raw_content from e.end_offset + 1 for :n), e.purpose "
            "FROM decision_evidence e JOIN source_documents s ON s.id = e.document_id "
            "WHERE e.decision_id = ANY(:ids) "
            "ORDER BY e.purpose = 'reference', s.title, e.start_offset, e.id"
        ),
        {"ids": decision_ids, "n": CONTEXT_CHARS},
    )
    return [(row[0], row[1], Passage(*row[2:])) for row in rows]


async def edges(session: AsyncSession, decision_id: UUID) -> list[Edge]:
    rows = await session.execute(
        text(
            "SELECT r.id, r.relationship_type, r.provenance, r.review_status, "
            "r.source_node_id = :x, n.id, n.node_type, coalesce(d.title, e.name), d.row_version "
            "FROM relationships r "
            "JOIN graph_nodes n ON n.id = CASE WHEN r.source_node_id = :x "
            "  THEN r.target_node_id ELSE r.source_node_id END "
            "LEFT JOIN decisions d ON d.id = n.id LEFT JOIN entities e ON e.id = n.id "
            "WHERE (r.source_node_id = :x OR r.target_node_id = :x) "
            "AND coalesce(d.title, e.name) IS NOT NULL "
            "ORDER BY r.relationship_type, 8, r.id"
        ),
        {"x": decision_id},
    )
    return [Edge(*row) for row in rows]


async def get_decision(session: AsyncSession, decision_id: UUID) -> DecisionDetail:
    summary = await get_summary(session, decision_id)
    own: list[Passage] = []
    by_statement: dict[UUID, list[Passage]] = {}
    for _, statement_id, passage in await passages(session, [decision_id]):
        if statement_id is None:
            own.append(passage)
        else:
            by_statement.setdefault(statement_id, []).append(passage)
    rows = await session.execute(
        text(
            "SELECT id, kind, body, provenance FROM decision_statements WHERE decision_id = :x "
            "ORDER BY array_position(ARRAY['context','problem','rationale','alternative',"
            "'constraint','consequence'], kind), body"
        ),
        {"x": decision_id},
    )
    statements = [
        Statement(id_, kind, body, provenance, by_statement.get(id_, []))
        for id_, kind, body, provenance in rows
    ]
    return DecisionDetail(summary, own, statements, await edges(session, decision_id))
