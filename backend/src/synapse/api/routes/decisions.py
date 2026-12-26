"""Reading and reviewing decisions."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict, Field

from synapse.api.context import Member, Reviewer
from synapse.domain.decisions import Provenance, StatementKind
from synapse.knowledge import decisions, graph, review
from synapse.knowledge.access import audit

router = APIRouter(prefix="/api/decisions", tags=["decisions"])

ReviewStatus = Literal["pending", "approved", "rejected"]
Status = Literal["proposed", "accepted", "superseded", "deprecated"]
Short = Annotated[str, Field(max_length=500)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class DecisionPage(BaseModel):
    items: list[decisions.DecisionSummary]
    total: int


class AtVersion(Body):
    row_version: int  # the version the reviewer was looking at


class Passage(Body):
    document_id: UUID
    text: Annotated[str, Field(min_length=1, max_length=5000)]


class StatementChange(Body):
    id: UUID | None = None
    kind: StatementKind
    body: Annotated[str, Field(max_length=5000)] = ""
    provenance: Provenance
    passage: Passage | None = None
    delete: bool = False


class DecisionChange(AtVersion):
    title: Short | None = None
    chosen_option: Short | None = None
    statements: Annotated[list[StatementChange], Field(max_length=50)] = []


class Supersession(Body):
    replaces: UUID
    row_version: int  # of the decision that is replaced


@router.get("")
async def list_decisions(
    caller: Member,
    review_status: ReviewStatus | None = None,
    status: Status | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    repository_id: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> DecisionPage:
    async with caller.session() as s:
        items, total = await decisions.list_decisions(
            s, review_status=review_status, status=status, query=q,
            repository_id=repository_id, limit=limit, offset=offset,
        )  # fmt: skip
    return DecisionPage(items=items, total=total)


@router.get("/{decision_id}")
async def get_decision(decision_id: UUID, caller: Member) -> decisions.DecisionDetail:
    async with caller.session() as s:
        found = await decisions.get_decision(s, decision_id)
        await audit(s, "decision.read", "decision", decision_id)
    return found


@router.get("/{decision_id}/history")
async def get_history(decision_id: UUID, caller: Member) -> list[decisions.DecisionSummary]:
    """The chain of decisions that replaced each other, oldest first."""
    async with caller.session() as s:
        return await graph.history(s, decision_id)


@router.post("/{decision_id}/approve")
async def approve(
    decision_id: UUID, body: AtVersion, caller: Reviewer
) -> decisions.DecisionSummary:
    async with caller.session() as s:
        await review.approve(s, decision_id, body.row_version)
        return await decisions.get_summary(s, decision_id)


@router.post("/{decision_id}/reject")
async def reject(decision_id: UUID, body: AtVersion, caller: Reviewer) -> decisions.DecisionSummary:
    async with caller.session() as s:
        await review.reject(s, decision_id, body.row_version)
        return await decisions.get_summary(s, decision_id)


@router.patch("/{decision_id}")
async def edit(
    decision_id: UUID, body: DecisionChange, caller: Reviewer
) -> decisions.DecisionDetail:
    changes = [
        review.StatementEdit(
            id=c.id, kind=c.kind, body=c.body, provenance=c.provenance, delete=c.delete,
            passage=review.PassageSelection(c.passage.document_id, c.passage.text)
            if c.passage else None,
        )
        for c in body.statements
    ]  # fmt: skip
    async with caller.session() as s:
        await review.edit(s, decision_id, body.row_version, title=body.title,
                          chosen_option=body.chosen_option, statements=changes)  # fmt: skip
        return await decisions.get_decision(s, decision_id)


@router.post("/{decision_id}/supersessions")
async def supersede(
    decision_id: UUID, body: Supersession, caller: Reviewer
) -> list[decisions.DecisionSummary]:
    """`decision_id` replaces `replaces`. Returns the history."""
    async with caller.session() as s:
        await review.supersede(s, decision_id, body.replaces, body.row_version)
        return await graph.history(s, decision_id)


@router.delete("/{decision_id}/supersessions/{old_id}", status_code=204)
async def reject_supersession(decision_id: UUID, old_id: UUID, caller: Reviewer) -> None:
    async with caller.session() as s:
        await review.reject_supersession(s, decision_id, old_id)
