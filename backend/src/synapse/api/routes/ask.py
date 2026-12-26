"""Questions, answered from the evidence that the caller may read."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from synapse.answering.service import ask
from synapse.answering.types import Claim, Evidence, Outcome
from synapse.api.context import Member, ServicesDep
from synapse.api.limits import ASK, check
from synapse.knowledge.access import audit
from synapse.knowledge.decisions import DecisionSummary

router = APIRouter(prefix="/api/ask", tags=["ask"])


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: Annotated[str, Field(min_length=2, max_length=1000)]


class Reply(BaseModel):
    outcome: Outcome
    claims: list[Claim]
    missing: str | None  # what the records do not say
    reason: str | None  # a code: why there is no generated answer
    replaced_by: list[DecisionSummary]  # when the answer cites a decision that is out of date
    evidence: list[Evidence]
    timings_ms: dict[str, float]


@router.post("")
async def ask_question(body: Question, caller: Member, svc: ServicesDep) -> Reply:
    await check(svc.redis, ASK, caller.org_id)
    result = await ask(caller.org_id, caller.user_id, body.question, make_client=svc.llm,
                       embedder=svc.embedder,
                       timeout_s=svc.settings.answer_timeout_s)  # fmt: skip
    read: set[UUID] = {e.decision_id for e in result.evidence if e.decision_id}
    async with caller.session() as s:
        await audit(s, "question.asked", "question", None)
        for decision_id in sorted(read):
            await audit(s, "decision.read", "decision", decision_id)
    return Reply(
        outcome=result.outcome,
        claims=result.answer.claims,
        missing=result.answer.missing,
        reason=result.reason,
        replaced_by=result.replacements,
        evidence=result.evidence,
        timings_ms=result.timings_ms,
    )
