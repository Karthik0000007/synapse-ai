"""The chain of decisions that replaced one another."""

from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.knowledge.decisions import DecisionSummary, get_summary

_STEP = {
    "older": ("source_node_id", "target_node_id"),
    "newer": ("target_node_id", "source_node_id"),
}


async def chain(
    session: AsyncSession, decision_id: UUID, direction: Literal["older", "newer"]
) -> list[UUID]:
    """Ids along approved SUPERSEDES edges, nearest first, without the start.

    Row-level security hides edges to decisions the user may not read, so the chain ends there.
    """
    here, there = _STEP[direction]
    rows = await session.execute(
        text(
            "WITH RECURSIVE walk(id, depth) AS ("  # noqa: S608 (column names from _STEP)
            f" SELECT r.{there}, 1 FROM relationships r WHERE r.{here} = :x"
            "   AND r.relationship_type = 'SUPERSEDES' AND r.review_status = 'approved'"
            f" UNION SELECT r.{there}, w.depth + 1 FROM relationships r"
            f"   JOIN walk w ON r.{here} = w.id"
            "   WHERE r.relationship_type = 'SUPERSEDES' AND r.review_status = 'approved'"
            ") SELECT id FROM walk GROUP BY id ORDER BY max(depth), id"
        ),
        {"x": decision_id},
    )
    return list(rows.scalars().all())


async def history(session: AsyncSession, decision_id: UUID) -> list[DecisionSummary]:
    """The whole chain that the user may read, oldest first, this decision included."""
    this = await get_summary(session, decision_id)
    older = await chain(session, decision_id, "older")
    newer = await chain(session, decision_id, "newer")
    before = [await get_summary(session, d) for d in reversed(older)]
    return [*before, this, *[await get_summary(session, d) for d in newer]]
