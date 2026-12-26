"""What a reviewer can do. Each function runs in the caller's transaction, as the API role
and with the reviewer's own access, and writes one audit row.

`expected_row_version` is the version the reviewer was looking at. If it is no longer
current, nothing changes and the caller gets a conflict: two reviewers cannot both win.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.domain.decisions import Provenance, StatementKind, rationale_status
from synapse.domain.spans import Span
from synapse.extraction.evidence import verify_evidence
from synapse.knowledge.access import audit, require_role
from synapse.knowledge.decisions import DecisionSummary, get_summary
from synapse.knowledge.errors import Conflict, Invalid, NotFound


@dataclass(frozen=True, slots=True)
class PassageSelection:
    """Text the reviewer selected in a source document. The server finds its position."""

    document_id: UUID
    text: str


@dataclass(frozen=True, slots=True)
class StatementEdit:
    """`id` None adds a statement; `delete` removes one. Marking a statement explicit, or
    rewording an explicit one, needs a selected passage."""

    id: UUID | None
    kind: StatementKind
    body: str
    provenance: Provenance
    passage: PassageSelection | None = None
    delete: bool = False


async def _claim(session: AsyncSession, decision_id: UUID, expected: int) -> DecisionSummary:
    """Lock the decision at the version the reviewer saw, and move to the next version."""
    await require_role(session, "reviewer")
    before = await get_summary(session, decision_id)  # NotFound if missing or not readable
    claimed = await session.execute(
        text(
            "UPDATE decisions SET row_version = row_version + 1 "
            "WHERE id = :x AND row_version = :v RETURNING 1"
        ),
        {"x": decision_id, "v": expected},
    )
    if claimed.scalar_one_or_none() is None:
        raise Conflict("stale_version")
    return before


async def _set_review(session: AsyncSession, decision_id: UUID, expected: int, to: str) -> None:
    await _claim(session, decision_id, expected)
    await session.execute(
        text("UPDATE decisions SET review_status = :s WHERE id = :x"),
        {"s": to, "x": decision_id},
    )
    # Links to services, technologies and so on share the decision's fate. A SUPERSEDES edge
    # changes another decision, so it is approved separately; it ends with a rejection.
    await session.execute(
        text(
            "UPDATE relationships SET review_status = :s WHERE source_node_id = :x "
            "AND relationship_type <> 'SUPERSEDES'"
        ),
        {"s": to, "x": decision_id},
    )
    if to == "rejected":
        await _undo_supersessions(session, decision_id)


async def _undo_supersessions(session: AsyncSession, decision_id: UUID) -> None:
    """A rejected decision replaces nothing: the decisions it replaced are valid again."""
    replaced = await session.execute(
        text(
            "SELECT target_node_id FROM relationships WHERE source_node_id = :x "
            "AND relationship_type = 'SUPERSEDES' AND review_status = 'approved' FOR UPDATE"
        ),
        {"x": decision_id},
    )
    old_ids = list(replaced.scalars().all())
    await session.execute(
        text(
            "UPDATE relationships SET review_status = 'rejected' WHERE relationship_type = "
            "'SUPERSEDES' AND (source_node_id = :x OR target_node_id = :x)"
        ),
        {"x": decision_id},
    )
    await session.execute(
        text(
            "UPDATE decisions SET status = 'accepted', row_version = row_version + 1 "
            "WHERE id = ANY(:old) AND status = 'superseded' AND NOT EXISTS ("
            " SELECT 1 FROM relationships r WHERE r.target_node_id = decisions.id "
            " AND r.relationship_type = 'SUPERSEDES' AND r.review_status = 'approved')"
        ),
        {"old": old_ids},
    )


async def approve(session: AsyncSession, decision_id: UUID, expected_row_version: int) -> None:
    await _set_review(session, decision_id, expected_row_version, "approved")
    await audit(session, "decision.approved", "decision", decision_id)


async def reject(session: AsyncSession, decision_id: UUID, expected_row_version: int) -> None:
    await _set_review(session, decision_id, expected_row_version, "rejected")
    await audit(session, "decision.rejected", "decision", decision_id)


async def supersede(
    session: AsyncSession, new_id: UUID, old_id: UUID, expected_row_version: int
) -> None:
    """Record that `new_id` replaces `old_id`. The version is the old decision's, because that
    is the one that changes. Both must be approved."""
    if new_id == old_id:
        raise Invalid("same_decision")
    old = await _claim(session, old_id, expected_row_version)
    new = await get_summary(session, new_id)
    if old.review_status != "approved" or new.review_status != "approved":
        raise Conflict("not_approved")
    try:
        async with session.begin_nested():
            await session.execute(
                text(
                    "INSERT INTO relationships (organization_id, source_node_id, target_node_id, "
                    "relationship_type, provenance, review_status) "
                    "VALUES (app_org(), :new, :old, 'SUPERSEDES', 'inferred', 'approved') "
                    "ON CONFLICT (source_node_id, target_node_id, relationship_type) "
                    "DO UPDATE SET review_status = 'approved'"
                ),
                {"new": new_id, "old": old_id},
            )
    except DBAPIError as exc:
        diag = getattr(exc.orig, "diag", None)
        if diag is not None and diag.constraint_name == "supersedes_acyclic":
            raise Conflict("supersession_cycle") from None
        raise
    await session.execute(
        text("UPDATE decisions SET status = 'superseded' WHERE id = :x"), {"x": old_id}
    )
    await audit(session, "decision.superseded", "decision", old_id)


async def reject_supersession(session: AsyncSession, new_id: UUID, old_id: UUID) -> None:
    await require_role(session, "reviewer")
    changed = await session.execute(
        text(
            "UPDATE relationships SET review_status = 'rejected' WHERE source_node_id = :new "
            "AND target_node_id = :old AND relationship_type = 'SUPERSEDES' "
            "AND review_status = 'pending' RETURNING 1"
        ),
        {"new": new_id, "old": old_id},
    )
    if changed.scalar_one_or_none() is None:
        raise NotFound
    await audit(session, "supersession.rejected", "decision", old_id)


async def edit(
    session: AsyncSession,
    decision_id: UUID,
    expected_row_version: int,
    *,
    title: str | None = None,
    chosen_option: str | None = None,
    statements: Sequence[StatementEdit] = (),
) -> None:
    await _claim(session, decision_id, expected_row_version)
    if title is not None:
        if not title.strip():
            raise Invalid("title_required")
        await session.execute(
            text("UPDATE decisions SET title = :t WHERE id = :x"),
            {"t": title.strip(), "x": decision_id},
        )
    if chosen_option is not None:
        await session.execute(
            text("UPDATE decisions SET chosen_option = nullif(:c, '') WHERE id = :x"),
            {"c": chosen_option.strip(), "x": decision_id},
        )
    for change in statements:
        await _edit_statement(session, decision_id, change)

    rows = await session.execute(
        text("SELECT kind, provenance FROM decision_statements WHERE decision_id = :x"),
        {"x": decision_id},
    )
    await session.execute(
        text("UPDATE decisions SET rationale_status = :r WHERE id = :x"),
        {"r": rationale_status((kind, provenance) for kind, provenance in rows), "x": decision_id},
    )
    await audit(session, "decision.edited", "decision", decision_id)


async def _edit_statement(session: AsyncSession, decision_id: UUID, change: StatementEdit) -> None:
    body = " ".join(change.body.split())
    current = None
    if change.id is not None:
        current = (
            await session.execute(
                text(
                    "SELECT body, provenance FROM decision_statements "
                    "WHERE id = :s AND decision_id = :x"
                ),
                {"s": change.id, "x": decision_id},
            )
        ).one_or_none()
        if current is None:
            raise NotFound
    if change.delete:
        await session.execute(
            text("DELETE FROM decision_statements WHERE id = :s"), {"s": change.id}
        )
        return
    if not body:
        raise Invalid("body_required")

    still_proved = current is not None and current.provenance == "explicit" and current.body == body
    evidence = None
    if change.provenance == "explicit" and not still_proved:
        if change.passage is None:
            raise Invalid("passage_required")
        evidence = await _find_passage(session, decision_id, change.passage)

    statement_id = change.id or uuid4()
    # Evidence for the old wording proves nothing about the new one.
    if change.id is not None and not still_proved:
        await session.execute(
            text("DELETE FROM decision_evidence WHERE statement_id = :s"), {"s": statement_id}
        )
    await session.execute(
        text(
            "INSERT INTO decision_statements (id, organization_id, decision_id, kind, body, "
            "provenance) VALUES (:s, app_org(), :x, :kind, :body, :p) ON CONFLICT (id) "
            "DO UPDATE SET kind = excluded.kind, body = excluded.body, "
            "provenance = excluded.provenance"
        ),
        {"s": statement_id, "x": decision_id, "kind": change.kind, "body": body,
         "p": change.provenance},
    )  # fmt: skip
    if evidence is not None:
        document_id, span, quote = evidence
        await session.execute(
            text(
                "INSERT INTO decision_evidence (organization_id, decision_id, statement_id, "
                "document_id, start_offset, end_offset, quote) "
                "VALUES (app_org(), :x, :s, :d, :a, :b, :q)"
            ),
            {"x": decision_id, "s": statement_id, "d": document_id, "a": span.start,
             "b": span.end, "q": quote},
        )  # fmt: skip


async def _find_passage(
    session: AsyncSession, decision_id: UUID, selection: PassageSelection
) -> tuple[UUID, Span, str]:
    """Only documents this decision already rests on. A passage from another, restricted
    document would silently hide the decision from everyone else."""
    raw: str | None = (
        await session.execute(
            text(
                "SELECT s.raw_content FROM source_documents s WHERE s.id = :d AND EXISTS "
                "(SELECT 1 FROM decision_evidence e "
                " WHERE e.document_id = s.id AND e.decision_id = :x)"
            ),
            {"d": selection.document_id, "x": decision_id},
        )
    ).scalar_one_or_none()
    if raw is None:
        raise NotFound
    span = verify_evidence(raw, selection.text, Span(0, len(raw)))
    if span is None:  # absent, too short, or there more than once: select a longer passage
        raise Invalid("passage_not_unique")
    return selection.document_id, span, raw[span.start : span.end]
