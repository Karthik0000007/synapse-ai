"""Answers from evidence, with a scripted model."""

import json
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.answering.service import AbstentionPolicy, AskResult, ask
from synapse.db.session import tenant_session
from synapse.knowledge.review import approve, supersede
from synapse.llm.base import DataPolicyError, ProviderUnavailable
from synapse.llm.fake import FakeLLM
from synapse.text.terms import search_terms
from tests.integration.test_review import new_decision, reviewers  # noqa: F401 (fixture)
from tests.security.conftest import World, world  # noqa: F401 (fixture)

QUESTION = "Why did we choose PostgreSQL?"


@pytest.fixture
async def ready(reviewers: World, owner_engine: AsyncEngine) -> World:
    async with owner_engine.begin() as conn:  # the seed indexes D2 under one compound word only
        await conn.execute(
            text("INSERT INTO term_postings (organization_id, chunk_id, term, tf) "
                 "VALUES (:o, :c, :t, 1)"),
            {"o": reviewers.org_a, "c": reviewers.c2, "t": search_terms("payroll")[0]},
        )  # fmt: skip
    async with tenant_session(reviewers.org_a, reviewers.ben, "app") as s:
        await approve(s, reviewers.x1, 1)
        await approve(s, reviewers.x2, 1)
    return reviewers


def says(
    *claims: tuple[str, str, list[str]], sufficient: bool = True, missing: str = ""
) -> FakeLLM:
    reply = {"sufficient": sufficient, "missing": missing,
             "claims": [{"text": t, "kind": k, "evidence_ids": i}
                        for t, k, i in claims]}  # fmt: skip
    return FakeLLM(lambda _s, _d, _t: reply)


async def question(w: World, user: UUID, llm: Any, q: str = QUESTION, **kw: Any) -> AskResult:
    return await ask(w.org_a, user, q, make_client=lambda _allowed: llm, **kw)


async def test_answer_cites_stored_text(ready: World) -> None:
    result = await question(ready, ready.ana, says(("For durability.", "documented", ["E2"])))
    assert result.outcome == "answered"
    cited = next(e for e in result.evidence if e.evidence_id == "E2")
    assert cited.text == "Audit needs durability"
    assert cited.quote == "We chose PostgreSQL for the audit log."


async def test_prompt_holds_only_what_the_user_may_read(ready: World) -> None:
    for user, sees in ((ready.ana, False), (ready.ben, True)):
        llm = says(("x", "documented", ["E1"]))
        await question(ready, user, llm, "PostgreSQL payroll secret-pay cost")
        [(system, data)] = llm.calls
        assert ("secret-pay because" in data) is sees
        assert "secret-pay" not in system
        ids = [e["id"] for e in json.loads(data)["evidence"]]
        assert ids == [f"E{n}" for n in range(1, len(ids) + 1)]


async def test_fabricated_citation_never_reaches_the_user(ready: World) -> None:
    result = await question(ready, ready.ana, says(("Because of cost.", "documented", ["E77"])))
    assert result.outcome == "abstained"
    assert result.answer.claims == []


async def test_model_abstains_and_says_what_is_missing(ready: World) -> None:
    llm = says(sufficient=False, missing="The reason is not recorded.")
    result = await question(ready, ready.ana, llm)
    assert (result.outcome, result.reason) == ("abstained", "insufficient_evidence")
    assert result.answer.missing == "The reason is not recorded."


async def test_no_evidence_never_calls_the_model(ready: World) -> None:
    llm = says(("x", "documented", ["E1"]))
    result = await question(ready, ready.ana, llm, "昼食のおすすめは何ですか")
    assert (result.outcome, result.reason) == ("abstained", "no_evidence")
    strict = await question(ready, ready.ana, llm, policy=AbstentionPolicy(min_bm25=1000))
    assert strict.outcome == "abstained"
    assert llm.calls == []


@pytest.mark.parametrize(
    ("error", "reason"),
    [(ProviderUnavailable("timeout"), "timeout"), (DataPolicyError(), "training_not_allowed")],
)
async def test_outage_returns_search_results(ready: World, error: Exception, reason: str) -> None:
    class Down(FakeLLM):
        async def structured(self, **_: Any) -> Any:
            raise error

    result = await question(ready, ready.ana, Down())
    assert (result.outcome, result.reason) == ("search_only", reason)
    assert result.evidence


async def test_works_without_any_model(ready: World) -> None:
    result = await question(ready, ready.ana, None)
    assert (result.outcome, result.reason) == ("search_only", "no_provider")
    assert result.evidence


async def test_superseded_answer_names_the_replacement(ready: World) -> None:
    w = ready
    newer = await new_decision(w, w.d1)
    async with tenant_session(w.org_a, w.ana, "app") as s:
        version = (
            await s.execute(text("SELECT row_version FROM decisions WHERE id=:x"), {"x": w.x1})
        ).scalar_one()
        await supersede(s, newer, w.x1, version)
    first = await question(w, w.ana, None)
    old = next(e.evidence_id for e in first.evidence if e.decision_id == w.x1)
    result = await question(w, w.ana, says(("It was PostgreSQL.", "documented", [old])))
    assert [d.id for d in result.replacements] == [newer]


async def test_unapproved_decisions_are_not_evidence(world: World) -> None:
    result = await question(world, world.ana, None)
    assert all(e.decision_id is None for e in result.evidence)
