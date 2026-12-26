"""Question in, checked answer out.

    search ──► gate 1: any usable evidence? ──► model ──► validate ──► gate 2: any claim left?

Both gates end in an abstention. If no model can answer, the passages are returned as they
are, with the reason, instead of an error.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text

from synapse.answering.citations import validate
from synapse.answering.context import build_evidence
from synapse.answering.generate import generate
from synapse.answering.types import Answer, Evidence, Outcome
from synapse.db.session import tenant_session
from synapse.knowledge.decisions import DecisionSummary, get_summary
from synapse.llm.base import LLMClient, LLMError
from synapse.observability.logging import get_logger
from synapse.observability.metrics import ANSWERS, RETRIEVAL_SECONDS
from synapse.observability.tracing import span
from synapse.retrieval.expansion import expand
from synapse.retrieval.pipeline import retrieve
from synapse.retrieval.types import Embedder, Reranker, RetrievalConfig, Stage

log = get_logger(__name__)

MAX_ANSWER_TOKENS = 4000
PROMPT_OVERHEAD_TOKENS = 1500

ClientFactory = Callable[[bool], LLMClient | None]  # given the organisation's training flag


@dataclass(frozen=True, slots=True)
class AbstentionPolicy:
    """Gate 1. A question passes if either score reaches its minimum."""

    min_bm25: float = 0.0
    min_similarity: float = 0.0

    def enough(self, bm25: float, similarity: float) -> bool:
        return (bm25 > 0 and bm25 >= self.min_bm25) or (
            similarity > 0 and similarity >= self.min_similarity
        )


@dataclass(slots=True)
class AskResult:
    outcome: Outcome
    answer: Answer
    evidence: list[Evidence]
    replacements: list[DecisionSummary] = field(default_factory=list)
    reason: str | None = None  # why there is no generated answer
    timings_ms: dict[str, float] = field(default_factory=dict)


async def ask(
    org_id: UUID,
    user_id: UUID,
    question: str,
    *,
    make_client: ClientFactory,
    stage: Stage = "R4",
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    config: RetrievalConfig | None = None,
    policy: AbstentionPolicy | None = None,
    k: int = 5,
    timeout_s: float = 60.0,
) -> AskResult:
    with span("answer"):
        result = await _ask(
            org_id, user_id, question, make_client, stage, embedder, reranker, config,
            policy or AbstentionPolicy(), k, timeout_s,
        )  # fmt: skip
    ANSWERS.labels(result.outcome, result.reason or "").inc()
    for part, ms in result.timings_ms.items():
        if part != "generate":  # measured as a model call
            RETRIEVAL_SECONDS.labels(part).observe(ms / 1000)
    return result


async def _ask(
    org_id: UUID,
    user_id: UUID,
    question: str,
    make_client: ClientFactory,
    stage: Stage,
    embedder: Embedder | None,
    reranker: Reranker | None,
    config: RetrievalConfig | None,
    policy: AbstentionPolicy,
    k: int,
    timeout_s: float,
) -> AskResult:
    if embedder is None and stage != "R0":
        stage = "R1"
    async with tenant_session(org_id, user_id, "app") as s:
        allowed: bool = (
            await s.execute(
                text("SELECT allow_training_providers FROM organizations WHERE id = app_org()")
            )
        ).scalar_one()
        found = await retrieve(s, question, stage, k=k, embedder=embedder, reranker=reranker,
                               config=config)  # fmt: skip
        if stage == "R1":  # the graph needs no embedding model
            found.decisions = await expand(s, found.decisions)
        client = make_client(allowed)
        window = client.context_window if client else 32_000
        output = min(MAX_ANSWER_TOKENS, window // 4)
        budget = min(20_000, window - 2 * output - PROMPT_OVERHEAD_TOKENS)
        evidence = await build_evidence(s, found, max_tokens=max(500, budget))

    timings = {k: round(v, 1) for k, v in found.timings_ms.items()}
    if not evidence or not policy.enough(found.best_bm25, found.best_similarity):
        return AskResult("abstained", Answer(abstained=True), evidence, reason="no_evidence",
                         timings_ms=timings)  # fmt: skip
    if client is None:
        return AskResult("search_only", Answer(), evidence, reason="no_provider",
                         timings_ms=timings)  # fmt: skip

    started = time.perf_counter()
    try:
        async with asyncio.timeout(timeout_s):
            raw = await generate(client, question, evidence, max_tokens=output)
    except (LLMError, TimeoutError) as exc:
        code = exc.code if isinstance(exc, LLMError) else "timeout"
        log.warning("answer_not_generated", error=code)
        return AskResult("search_only", Answer(), evidence, reason=code, timings_ms=timings)
    timings["generate"] = round((time.perf_counter() - started) * 1000, 1)

    answer = validate(raw, {e.evidence_id: e for e in evidence})
    log.info(
        "question_answered",
        evidence=len(evidence),
        claims=len(answer.claims),
        removed=len(raw.claims) - len(answer.claims),
        abstained=answer.abstained,
    )
    if answer.abstained:
        return AskResult("abstained", answer, evidence, reason="insufficient_evidence",
                         timings_ms=timings)  # fmt: skip
    async with tenant_session(org_id, user_id, "app") as s:
        replacements = [await get_summary(s, d) for d in answer.superseded_notice]
    return AskResult("answered", answer, evidence, replacements, timings_ms=timings)
