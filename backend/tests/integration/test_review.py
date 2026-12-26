"""Review, history and supersession, as the API role with each user's own access."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from synapse.db.session import tenant_session
from synapse.knowledge.decisions import get_decision, list_decisions
from synapse.knowledge.errors import Conflict, Forbidden, Invalid, NotFound
from synapse.knowledge.graph import history
from synapse.knowledge.review import (
    PassageSelection,
    StatementEdit,
    approve,
    edit,
    reject,
    reject_supersession,
    supersede,
)
from tests.security.conftest import World, world  # noqa: F401 (fixture)


@pytest.fixture
async def reviewers(world: World, owner_engine: AsyncEngine) -> World:
    """ana reviews what is public; ben also reads the restricted document D2."""
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE memberships SET role = 'reviewer' WHERE user_id IN (:a, :b)"),
            {"a": world.ana, "b": world.ben},
        )
    return world


@asynccontextmanager
async def as_user(world: World, user: UUID) -> AsyncIterator[AsyncSession]:
    async with tenant_session(world.org_a, user, "app") as s:
        yield s


async def new_decision(w: World, document: UUID, quote: str = "We chose") -> UUID:
    """An approved decision with evidence in `document`."""
    x = uuid4()
    async with tenant_session(w.org_a, None, "worker") as s:
        for sql in (
            "INSERT INTO graph_nodes (id, organization_id, node_type) VALUES (:x, :o, 'decision')",
            "INSERT INTO decisions (id, organization_id, title, status, rationale_status, "
            "confidence, extractor_version, review_status) VALUES "
            "(:x, :o, 'D', 'accepted', 'unavailable', 0.5, 'test', 'approved')",
            "INSERT INTO decision_evidence (organization_id, decision_id, document_id, "
            "start_offset, end_offset, quote) VALUES (:o, :x, :d, 0, 8, :q)",
        ):
            params: dict[str, Any] = {"x": x, "o": w.org_a, "d": document, "q": quote}
            await s.execute(text(sql), {k: v for k, v in params.items() if f":{k}" in sql})
    return x


async def audit_rows(w: World) -> list[tuple[Any, ...]]:
    async with tenant_session(w.org_a, None, "worker") as s:
        rows = await s.execute(
            text("SELECT action, actor_id, resource_id FROM audit_logs WHERE action <> 'seed' "
                 "ORDER BY id")
        )  # fmt: skip
        return [tuple(r) for r in rows]


async def test_approve(reviewers: World) -> None:
    w = reviewers
    async with as_user(w, w.ana) as s:
        await approve(s, w.x1, 1)
    async with as_user(w, w.ana) as s:
        detail = await get_decision(s, w.x1)
    assert detail.decision.review_status == "approved"
    assert detail.decision.row_version == 2
    assert [e.review_status for e in detail.edges] == ["approved"]
    assert await audit_rows(w) == [("decision.approved", w.ana, w.x1)]


async def test_member_is_refused(world: World) -> None:
    for action in (approve, reject):
        with pytest.raises(Forbidden):
            async with as_user(world, world.ana) as s:
                await action(s, world.x1, 1)
    with pytest.raises(Forbidden):
        async with as_user(world, world.ana) as s:
            await edit(s, world.x1, 1, title="x")
    assert await audit_rows(world) == []


async def test_unreadable_decision_is_not_found(reviewers: World) -> None:
    w = reviewers
    with pytest.raises(NotFound):
        async with as_user(w, w.ana) as s:
            await approve(s, w.x2, 1)
    async with as_user(w, w.ben) as s:
        await approve(s, w.x2, 1)


async def test_stale_version_changes_nothing(reviewers: World) -> None:
    w = reviewers
    async with as_user(w, w.ana) as s:
        await approve(s, w.x1, 1)
    with pytest.raises(Conflict, match="stale_version"):
        async with as_user(w, w.ben) as s:
            await reject(s, w.x1, 1)
    async with as_user(w, w.ana) as s:
        assert (await get_decision(s, w.x1)).decision.review_status == "approved"


async def test_two_reviewers_cannot_both_win(reviewers: World) -> None:
    w = reviewers

    async def act(user: UUID, action: Any) -> str:
        try:
            async with as_user(w, user) as s:
                await action(s, w.x1, 1)
        except Conflict:
            return "conflict"
        return "ok"

    results = await asyncio.gather(act(w.ana, approve), act(w.ben, reject))
    assert sorted(results) == ["conflict", "ok"]
    assert len(await audit_rows(w)) == 1


async def test_supersede_keeps_the_old_decision_readable(reviewers: World) -> None:
    w = reviewers
    newer, newest = await new_decision(w, w.d1), await new_decision(w, w.d1)
    async with as_user(w, w.ana) as s:
        await approve(s, w.x1, 1)
        await supersede(s, newer, w.x1, 2)
        await supersede(s, newest, newer, 1)
    async with as_user(w, w.ana) as s:
        for start in (w.x1, newer, newest):
            assert [d.id for d in await history(s, start)] == [w.x1, newer, newest]
        assert [d.status for d in await history(s, w.x1)] == [
            "superseded", "superseded", "accepted"]  # fmt: skip
        assert (await get_decision(s, w.x1)).evidence


async def test_supersede_needs_two_approved_decisions(reviewers: World) -> None:
    w = reviewers
    newer = await new_decision(w, w.d1)
    with pytest.raises(Conflict, match="not_approved"):
        async with as_user(w, w.ana) as s:
            await supersede(s, newer, w.x1, 1)


async def test_cycle_is_rejected(reviewers: World) -> None:
    w = reviewers
    a, b = await new_decision(w, w.d1), await new_decision(w, w.d1)
    async with as_user(w, w.ana) as s:
        await supersede(s, a, b, 1)
    with pytest.raises(Conflict, match="supersession_cycle"):
        async with as_user(w, w.ana) as s:
            await supersede(s, b, a, 1)


async def test_cycle_through_a_hidden_decision_is_rejected(reviewers: World) -> None:
    """ana cannot see the middle of a → hidden → c, but c → a must still be refused."""
    w = reviewers
    a, c = await new_decision(w, w.d1), await new_decision(w, w.d1)
    hidden = await new_decision(w, w.d2, "Payroll ")
    async with as_user(w, w.ben) as s:
        await supersede(s, a, hidden, 1)
        await supersede(s, hidden, c, 1)
    async with as_user(w, w.ana) as s:
        assert [d.id for d in await history(s, a)] == [a]
    with pytest.raises(Conflict, match="supersession_cycle"):
        async with as_user(w, w.ana) as s:
            await supersede(s, c, a, 1)


async def test_concurrent_approvals_cannot_form_a_cycle(reviewers: World) -> None:
    w = reviewers
    a, b = await new_decision(w, w.d1), await new_decision(w, w.d1)

    async def link(user: UUID, new: UUID, old: UUID) -> str:
        try:
            async with as_user(w, user) as s:
                await supersede(s, new, old, 1)
        except Conflict as exc:
            return exc.code
        except Exception as exc:  # a deadlock is broken by PostgreSQL: one side fails
            return type(exc).__name__
        return "ok"

    results = await asyncio.gather(link(w.ana, a, b), link(w.ben, b, a))
    assert results.count("ok") == 1


async def test_rejecting_the_replacement_restores_the_old_decision(reviewers: World) -> None:
    w = reviewers
    newer = await new_decision(w, w.d1)
    async with as_user(w, w.ana) as s:
        await approve(s, w.x1, 1)
        await supersede(s, newer, w.x1, 2)
        await reject(s, newer, 1)
    async with as_user(w, w.ana) as s:
        assert (await get_decision(s, w.x1)).decision.status == "accepted"
        assert [d.id for d in await history(s, w.x1)] == [w.x1]


async def test_reject_a_proposed_supersession(reviewers: World) -> None:
    w = reviewers
    newer = await new_decision(w, w.d1)
    async with tenant_session(w.org_a, None, "worker") as s:
        await s.execute(
            text("INSERT INTO relationships (organization_id, source_node_id, target_node_id, "
                 "relationship_type, provenance) VALUES (:o, :n, :x, 'SUPERSEDES', 'explicit')"),
            {"o": w.org_a, "n": newer, "x": w.x1},
        )  # fmt: skip
    async with as_user(w, w.ana) as s:
        await reject_supersession(s, newer, w.x1)
    with pytest.raises(NotFound):
        async with as_user(w, w.ana) as s:
            await reject_supersession(s, newer, w.x1)


# ------------------------------------------------------------------ edit


def reworded(w: World, passage: str | None, provenance: Any = "explicit") -> StatementEdit:
    chosen = PassageSelection(w.d1, passage) if passage else None
    return StatementEdit(w.s1, "rationale", "Durable storage is needed", provenance, chosen)


async def test_rewording_an_explicit_statement_needs_a_passage(reviewers: World) -> None:
    w = reviewers
    with pytest.raises(Invalid, match="passage_required"):
        async with as_user(w, w.ana) as s:
            await edit(s, w.x1, 1, statements=[reworded(w, None)])
    async with as_user(w, w.ana) as s:
        await edit(s, w.x1, 1, statements=[reworded(w, "PostgreSQL for the audit log")])
    async with as_user(w, w.ana) as s:
        [statement] = (await get_decision(s, w.x1)).statements
    assert statement.body == "Durable storage is needed"
    assert [p.quote for p in statement.evidence] == ["PostgreSQL for the audit log"]


async def test_inferred_wording_drops_the_old_evidence(reviewers: World) -> None:
    w = reviewers
    async with as_user(w, w.ana) as s:
        await edit(s, w.x1, 1, statements=[reworded(w, None, "inferred")])
    async with as_user(w, w.ana) as s:
        detail = await get_decision(s, w.x1)
    assert detail.decision.rationale_status == "inferred"
    assert detail.statements[0].evidence == []


@pytest.mark.parametrize("selected", ["We chose MySQL", "o", "for the audit log. And more"])
async def test_passage_must_be_in_the_document(reviewers: World, selected: str) -> None:
    w = reviewers
    with pytest.raises(Invalid, match="passage_not_unique"):
        async with as_user(w, w.ana) as s:
            await edit(s, w.x1, 1, statements=[reworded(w, selected)])


async def test_passage_from_an_unrelated_document_is_refused(reviewers: World) -> None:
    w = reviewers
    change = StatementEdit(w.s1, "rationale", "New", "explicit",
                           PassageSelection(w.d2, "Payroll moves to secret-pay"))  # fmt: skip
    for user in (w.ana, w.ben):
        with pytest.raises(NotFound):
            async with as_user(w, user) as s:
                await edit(s, w.x1, 1, statements=[change])


async def test_add_and_delete_a_statement(reviewers: World) -> None:
    w = reviewers
    async with as_user(w, w.ana) as s:
        await edit(
            s, w.x1, 1, title=" 監査ログ ", chosen_option="PostgreSQL",
            statements=[StatementEdit(None, "constraint", "7年間保管", "inferred"),
                        StatementEdit(w.s1, "rationale", "", "explicit", delete=True)],
        )  # fmt: skip
    async with as_user(w, w.ana) as s:
        detail = await get_decision(s, w.x1)
    assert (detail.decision.title, detail.decision.chosen_option) == ("監査ログ", "PostgreSQL")
    assert detail.decision.rationale_status == "unavailable"
    assert [(x.kind, x.body) for x in detail.statements] == [("constraint", "7年間保管")]


# ------------------------------------------------------------------ reading


async def test_passage_pieces_join_to_the_stored_text(reviewers: World) -> None:
    w = reviewers
    async with as_user(w, w.ana) as s:
        [passage] = (await get_decision(s, w.x1)).evidence
    assert passage.quote == "We chose PostgreSQL"
    assert (
        passage.before + passage.quote + passage.after == "We chose PostgreSQL for the audit log."
    )


async def test_list_filters(reviewers: World) -> None:
    w = reviewers
    async with as_user(w, w.ben) as s:
        assert (await list_decisions(s, review_status="pending"))[1] == 2
        found, total = await list_decisions(s, query="ｐｏｓｔｇｒｅ")  # full width
        assert (total, found[0].id) == (1, w.x1)
        assert (await list_decisions(s, query="%"))[1] == 0
        assert (await list_decisions(s, repository_id=w.repo_b))[1] == 0
    async with as_user(w, w.ana) as s:
        assert (await list_decisions(s))[1] == 1
