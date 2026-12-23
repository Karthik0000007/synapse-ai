"""Database-enforced product rules (PLAN.md §7 "Rules enforced by the database")."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from synapse.db.session import tenant_session
from tests.db_helpers import tenant_tables
from tests.security.conftest import World

CHECK_VIOLATION = "23514"


async def _new_decision(s: AsyncSession, world: World) -> uuid.UUID:
    x = uuid.uuid4()
    await s.execute(
        text(
            "INSERT INTO graph_nodes (id, organization_id, node_type) VALUES (:x, :a, 'decision')"
        ),
        {"x": x, "a": world.org_a},
    )
    await s.execute(
        text(
            "INSERT INTO decisions (id, organization_id, title, status, rationale_status, "
            "confidence, extractor_version) "
            "VALUES (:x, :a, 'New', 'proposed', 'inferred', 0.5, 'test')"
        ),
        {"x": x, "a": world.org_a},
    )
    return x


async def _new_statement(s: AsyncSession, world: World, x: uuid.UUID, provenance: str) -> uuid.UUID:
    st = uuid.uuid4()
    await s.execute(
        text(
            "INSERT INTO decision_statements (id, organization_id, decision_id, kind, body, "
            "provenance) VALUES (:s, :a, :x, 'rationale', 'Because', :p)"
        ),
        {"s": st, "a": world.org_a, "x": x, "p": provenance},
    )
    return st


async def test_explicit_without_evidence_rejected(world: World) -> None:
    with pytest.raises(DBAPIError) as err:
        async with tenant_session(world.org_a, None, "worker") as s:
            x = await _new_decision(s, world)
            await _new_statement(s, world, x, "explicit")
            # No evidence row: the deferred trigger fires at COMMIT.
    assert getattr(err.value.orig, "sqlstate", None) == CHECK_VIOLATION


async def test_explicit_with_evidence_accepted_in_any_order(world: World) -> None:
    async with tenant_session(world.org_a, None, "worker") as s:
        x = await _new_decision(s, world)
        st = await _new_statement(s, world, x, "explicit")  # evidence inserted afterwards
        await s.execute(
            text(
                "INSERT INTO decision_evidence (organization_id, decision_id, statement_id, "
                "document_id, start_offset, end_offset, quote) "
                "VALUES (:a, :x, :s, :d, 0, 8, 'We chose')"
            ),
            {"a": world.org_a, "x": x, "s": st, "d": world.d1},
        )


async def test_inferred_cannot_become_explicit(world: World) -> None:
    async with tenant_session(world.org_a, None, "worker") as s:
        x = await _new_decision(s, world)
        st = await _new_statement(s, world, x, "inferred")
    with pytest.raises(DBAPIError) as err:
        async with tenant_session(world.org_a, None, "worker") as s:
            await s.execute(
                text("UPDATE decision_statements SET provenance = 'explicit' WHERE id = :s"),
                {"s": st},
            )
    assert getattr(err.value.orig, "sqlstate", None) == CHECK_VIOLATION


async def test_deleting_document_deletes_decisions(world: World, owner_engine: AsyncEngine) -> None:
    async with tenant_session(world.org_a, world.ana, "app") as s:
        assert world.x2 not in {r[0] for r in await s.execute(text("SELECT id FROM decisions"))}

    async with tenant_session(world.org_a, None, "worker") as s:
        await s.execute(text("DELETE FROM source_documents WHERE id = :d"), {"d": world.d2})

    # Without the trigger, X2 would keep only its D1 evidence and become visible to ana.
    async with tenant_session(world.org_a, world.ana, "app") as s:
        visible = {r[0] for r in await s.execute(text("SELECT id FROM decisions"))}
    assert visible == {world.x1}

    async with owner_engine.connect() as conn:
        remaining = {
            r[0]
            for r in await conn.execute(
                text("SELECT id FROM graph_nodes WHERE node_type = 'decision'")
            )
        }
        orphan_evidence = (
            await conn.execute(
                text("SELECT count(*) FROM decision_evidence WHERE decision_id = :x"),
                {"x": world.x2},
            )
        ).scalar_one()
    assert remaining == {world.x1}
    assert orphan_evidence == 0


async def test_every_tenant_table_has_rls(owner_engine: AsyncEngine) -> None:
    """Step 4: any table with organization_id, including future ones, must have RLS on."""
    tables = await tenant_tables(owner_engine)
    async with owner_engine.connect() as conn:
        rows = dict(
            (
                await conn.execute(
                    text(
                        "SELECT relname, relrowsecurity FROM pg_class "
                        "WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'"
                    )
                )
            ).all()
        )
    missing = [t for t in [*tables, "organizations", "users"] if not rows.get(t)]
    assert not missing, f"RLS is off on: {missing}"
