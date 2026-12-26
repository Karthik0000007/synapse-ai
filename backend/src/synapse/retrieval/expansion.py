"""R4: from passages to decisions, and one step further through the graph.

A question such as "why did we drop MongoDB?" often matches the old document. The answer is in
the decision that replaced it, which may not share a single word with the question.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

Path = Literal["passage", "replaces", "replaced_by", "shared_entity"]


@dataclass(frozen=True, slots=True)
class FoundDecision:
    decision_id: UUID
    path: Path  # how it was reached
    via: UUID | None  # the decision it was reached from


async def decisions_for_chunks(
    session: AsyncSession, chunk_ids: Sequence[UUID]
) -> list[FoundDecision]:
    """Approved decisions whose evidence lies in these chunks, in the order of the chunks."""
    rows = await session.execute(
        text(
            "SELECT e.decision_id FROM unnest(CAST(:ids AS uuid[])) WITH ORDINALITY AS h(id, rank) "
            "JOIN document_chunks c ON c.id = h.id "
            "JOIN decision_evidence e ON e.document_id = c.document_id "
            "  AND e.start_offset < c.end_offset AND e.end_offset > c.start_offset "
            "JOIN decisions d ON d.id = e.decision_id AND d.review_status = 'approved' "
            "GROUP BY e.decision_id ORDER BY min(h.rank), e.decision_id"
        ),
        {"ids": list(chunk_ids)},
    )
    return [FoundDecision(i, "passage", None) for i in rows.scalars()]


_CHAIN = text("""
WITH RECURSIVE walk(id, via, path, depth) AS (
  SELECT x, CAST(NULL AS uuid), CAST(NULL AS text), 0 FROM unnest(CAST(:ids AS uuid[])) AS x
  UNION
  SELECT CASE WHEN r.source_node_id = w.id THEN r.target_node_id ELSE r.source_node_id END,
         w.id,
         CASE WHEN r.source_node_id = w.id THEN 'replaces' ELSE 'replaced_by' END,
         w.depth + 1
  FROM relationships r JOIN walk w
    ON (r.source_node_id = w.id AND coalesce(w.path, 'replaces') = 'replaces')
    OR (r.target_node_id = w.id AND coalesce(w.path, 'replaced_by') = 'replaced_by')
  WHERE r.relationship_type = 'SUPERSEDES' AND r.review_status = 'approved'
)
SELECT DISTINCT ON (w.id) w.id, w.path, w.via, w.depth FROM walk w
JOIN decisions d ON d.id = w.id AND d.review_status = 'approved'
WHERE w.depth > 0 ORDER BY w.id, w.depth
""")

_NEIGHBOURS = text("""
SELECT b.source_node_id, min(a.source_node_id::text)::uuid
FROM relationships a
JOIN relationships b ON b.target_node_id = a.target_node_id AND b.source_node_id <> a.source_node_id
JOIN decisions d ON d.id = b.source_node_id AND d.review_status = 'approved'
WHERE a.source_node_id = ANY(:ids) AND a.review_status = 'approved' AND b.review_status = 'approved'
  AND a.relationship_type <> 'SUPERSEDES' AND b.relationship_type <> 'SUPERSEDES'
GROUP BY b.source_node_id ORDER BY count(*) DESC, b.source_node_id LIMIT :n
""")


async def expand(
    session: AsyncSession, found: Sequence[FoundDecision], *, limit: int = 10
) -> list[FoundDecision]:
    """`found`, then what the graph adds: every decision in the same SUPERSEDES chains, and
    decisions about the same service, technology or problem. At most `limit` are added, and the
    chains come first: an outdated decision must never arrive without its replacement.

    Row-level security hides edges to unreadable decisions, so expansion cannot reach them.
    """
    ids = [f.decision_id for f in found]
    known = set(ids)
    added: list[FoundDecision] = []
    if not ids:
        return []
    chain = sorted(await session.execute(_CHAIN, {"ids": ids}),
                   key=lambda row: (row[1] != "replaced_by", row[3], row[0]))  # fmt: skip
    for decision_id, path, via, _ in chain:
        if decision_id not in known and len(added) < limit:
            known.add(decision_id)
            added.append(FoundDecision(decision_id, path, via))
    for decision_id, via in await session.execute(_NEIGHBOURS, {"ids": ids, "n": limit}):
        if decision_id not in known and len(added) < limit:
            known.add(decision_id)
            added.append(FoundDecision(decision_id, "shared_entity", via))
    return [*found, *added]
