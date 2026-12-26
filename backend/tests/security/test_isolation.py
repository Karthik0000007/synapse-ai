"""Tenant isolation is enforced by PostgreSQL row-level security (ADR-0003)."""

from typing import Literal
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from synapse.config import Settings
from synapse.db.session import TenantRole, tenant_session
from tests.db_helpers import tenant_tables
from tests.security.conftest import World

Role = Literal["app", "worker"]
ROLES: tuple[Role, ...] = ("app", "worker")

pytestmark = pytest.mark.usefixtures("world")

INSUFFICIENT_PRIVILEGE = "42501"
FOREIGN_KEY_VIOLATION = "23503"


def sqlstate(exc: DBAPIError) -> str | None:
    return getattr(exc.orig, "sqlstate", None)


async def ids(session: AsyncSession, sql: str) -> set[UUID]:
    return {r[0] for r in await session.execute(text(sql))}


async def test_other_org_sees_nothing(world: World, owner_engine: AsyncEngine) -> None:
    tables = await tenant_tables(owner_engine)
    assert len(tables) >= 15  # guards against an empty catalogue query
    for role in ROLES:
        async with tenant_session(world.org_b, world.chika, role) as s:
            for table in tables:
                n = (
                    await s.execute(
                        text(f"SELECT count(*) FROM {table} WHERE organization_id = :a"),
                        {"a": world.org_a},
                    )
                ).scalar_one()
                assert n == 0, f"{role} as chika sees {n} rows of org A in {table}"
            orgs = await ids(s, "SELECT id FROM organizations")
            assert orgs == {world.org_b}
            if role == "app":
                users = await ids(s, "SELECT id FROM users")
                assert users == {world.chika}
        # Sanity: B's own data is visible, so the zero counts above are meaningful.
        async with tenant_session(world.org_b, world.chika, role) as s:
            assert await ids(s, "SELECT id FROM source_documents") == {world.db1}


async def test_missing_context_sees_nothing(
    world: World, owner_engine: AsyncEngine, settings: Settings
) -> None:
    tables = await tenant_tables(owner_engine)
    for role in ROLES:
        engine = create_async_engine(settings.database_url(role))
        try:
            async with engine.connect() as conn:
                for table in [*tables, "organizations"]:
                    n = (await conn.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one()
                    assert n == 0, f"{role} without context sees {n} rows in {table}"
                if role == "app":
                    n = (await conn.execute(text("SELECT count(id) FROM users"))).scalar_one()
                    assert n == 0
        finally:
            await engine.dispose()


async def test_context_does_not_survive_transaction(world: World, settings: Settings) -> None:
    # One pooled connection only, so the second transaction must reuse the first's connection.
    engine = create_async_engine(settings.database_url("app"), pool_size=1, max_overflow=0)
    try:
        async with tenant_session(world.org_a, world.ana, "app", engine=engine) as s:
            pid_1 = (await s.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            assert await ids(s, "SELECT id FROM source_documents") == {world.d1}
        async with engine.connect() as conn:
            pid_2 = (await conn.execute(text("SELECT pg_backend_pid()"))).scalar_one()
            n = (await conn.execute(text("SELECT count(*) FROM source_documents"))).scalar_one()
            setting = (
                await conn.execute(text("SELECT current_setting('app.org_id', true)"))
            ).scalar_one()
        assert pid_1 == pid_2, "test needs the same pooled connection"
        assert n == 0
        assert setting in (None, "")
    finally:
        await engine.dispose()


async def test_restricted_document_hidden(world: World) -> None:
    async with tenant_session(world.org_a, world.ana, "app") as s:
        assert await ids(s, "SELECT id FROM source_documents") == {world.d1}
        assert await ids(s, "SELECT id FROM document_chunks") == {world.c1}
        assert await ids(s, "SELECT chunk_id FROM term_postings") == {world.c1}
        assert await ids(s, "SELECT chunk_id FROM embeddings") == {world.c1}
    async with tenant_session(world.org_a, world.ben, "app") as s:
        assert await ids(s, "SELECT id FROM source_documents") == {world.d1, world.d2}
        assert await ids(s, "SELECT id FROM document_chunks") == {world.c1, world.c2}
        assert await ids(s, "SELECT chunk_id FROM term_postings") == {world.c1, world.c2}
        assert await ids(s, "SELECT chunk_id FROM embeddings") == {world.c1, world.c2}


async def test_derived_decision_hidden(world: World) -> None:
    async with tenant_session(world.org_a, world.ana, "app") as s:
        assert await ids(s, "SELECT id FROM decisions") == {world.x1}
        assert await ids(s, "SELECT id FROM decision_statements") == {world.s1}
        assert await ids(s, "SELECT DISTINCT decision_id FROM decision_evidence") == {world.x1}
        assert await ids(s, "SELECT source_node_id FROM relationships") == {world.x1}
    async with tenant_session(world.org_a, world.ben, "app") as s:
        assert await ids(s, "SELECT id FROM decisions") == {world.x1, world.x2}
        assert await ids(s, "SELECT source_node_id FROM relationships") == {world.x1, world.x2}


async def test_entity_name_hidden(world: World) -> None:
    async with tenant_session(world.org_a, world.ana, "app") as s:
        names = {r[0] for r in await s.execute(text("SELECT name FROM entities"))}
    assert "secret-pay" not in names
    assert names == {"public-db"}
    async with tenant_session(world.org_a, world.ben, "app") as s:
        names = {r[0] for r in await s.execute(text("SELECT name FROM entities"))}
    assert names == {"public-db", "secret-pay"}


async def test_cross_tenant_reference_rejected(world: World) -> None:
    with pytest.raises(DBAPIError) as err:
        async with tenant_session(world.org_a, None, "worker") as s:
            await s.execute(
                text(
                    "INSERT INTO decision_evidence (organization_id, decision_id, document_id, "
                    "start_offset, end_offset, quote) VALUES (:a, :x1, :b_doc, 0, 3, 'Org')"
                ),
                {"a": world.org_a, "x1": world.x1, "b_doc": world.db1},
            )
    assert sqlstate(err.value) == FOREIGN_KEY_VIOLATION


@pytest.mark.parametrize("role", ROLES)
async def test_cross_tenant_write_rejected(world: World, role: Role) -> None:
    with pytest.raises(DBAPIError) as err:
        async with tenant_session(world.org_a, world.ana, role) as s:
            await s.execute(
                text(
                    "INSERT INTO audit_logs (organization_id, action, resource_type) "
                    "VALUES (:b, 'forged', 'test')"
                ),
                {"b": world.org_b},
            )
    assert sqlstate(err.value) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize("role", ROLES)
async def test_audit_log_is_append_only(world: World, role: Role) -> None:
    # Appending works ...
    async with tenant_session(world.org_a, world.ana, role) as s:
        await s.execute(
            text("INSERT INTO audit_logs (organization_id, action, resource_type) "
                 "VALUES (:a, 'appended', 'test')"),
            {"a": world.org_a},
        )  # fmt: skip
    # ... changing or removing does not.
    for sql in ("UPDATE audit_logs SET action = 'tampered'", "DELETE FROM audit_logs"):
        with pytest.raises(DBAPIError) as err:
            async with tenant_session(world.org_a, world.ana, role) as s:
                await s.execute(text(sql))
        assert sqlstate(err.value) == INSUFFICIENT_PRIVILEGE, sql


@pytest.mark.parametrize("role", ROLES)
async def test_password_hash_unreadable(world: World, role: Role) -> None:
    with pytest.raises(DBAPIError) as err:
        async with tenant_session(world.org_a, world.ana, role) as s:
            await s.execute(text("SELECT password_hash FROM users"))
    assert sqlstate(err.value) == INSUFFICIENT_PRIVILEGE


async def test_login_lookup_is_api_only(world: World, settings: Settings) -> None:
    """Login happens before an organisation is known, through one narrow function."""
    engine = create_async_engine(settings.database_url("app"))
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(text("SELECT id FROM find_login('ANA@a.example')"))
            ).one_or_none()
        assert row is not None and row[0] == world.ana
    finally:
        await engine.dispose()
    with pytest.raises(DBAPIError) as err:
        async with tenant_session(world.org_a, None, "worker") as s:
            await s.execute(text("SELECT * FROM find_login('ana@a.example')"))
    assert sqlstate(err.value) == INSUFFICIENT_PRIVILEGE


async def test_app_roles_are_unprivileged(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        owned = (
            await conn.execute(
                text(
                    "SELECT count(*) FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner "
                    "WHERE r.rolname IN ('synapse_app', 'synapse_worker')"
                )
            )
        ).scalar_one()
        roles = (
            await conn.execute(
                text(
                    "SELECT rolname, rolbypassrls, rolsuper, rolcreaterole, rolcreatedb "
                    "FROM pg_roles WHERE rolname IN ('synapse_app', 'synapse_worker')"
                )
            )
        ).all()
    assert owned == 0
    assert len(roles) == 2
    for name, bypass, superuser, createrole, createdb in roles:
        assert not (bypass or superuser or createrole or createdb), name


async def test_restricted_decision_node_hidden(world: World) -> None:
    """The bare graph node would reveal that X2 exists (ADR-0003)."""
    async with tenant_session(world.org_a, world.ana, "app") as s:
        nodes = await ids(s, "SELECT id FROM graph_nodes")
    assert nodes == {world.x1, world.e_public, world.e_secret}
    async with tenant_session(world.org_a, world.ben, "app") as s:
        nodes = await ids(s, "SELECT id FROM graph_nodes")
    assert nodes == {world.x1, world.x2, world.e_public, world.e_secret}


async def test_a_user_can_change_only_their_own_language(world: World) -> None:
    async with tenant_session(world.org_a, world.ana, "app") as s:
        own = await s.execute(
            text("UPDATE users SET locale = 'en' WHERE id = :u RETURNING 1"), {"u": world.ana}
        )
        assert own.scalar_one() == 1
        other = await s.execute(
            text("UPDATE users SET locale = 'en' WHERE id = :u RETURNING 1"), {"u": world.ben}
        )
        assert other.scalar_one_or_none() is None


async def test_the_api_cannot_change_the_list_of_embedding_models(world: World) -> None:
    with pytest.raises(DBAPIError) as caught:
        async with tenant_session(world.org_a, world.ana, "app") as s:
            await s.execute(text("UPDATE embedding_models SET revision = 'x'"))
    assert sqlstate(caught.value) == INSUFFICIENT_PRIVILEGE


@pytest.mark.parametrize("role", ["app", "worker"])
async def test_no_query_plan_is_shared_between_organisations(
    world: World, role: TenantRole
) -> None:
    """Connections are pooled across organisations. A cached plan made for a small one took
    more than 20 seconds in a large one, where a plan of its own takes a fraction of a second."""
    async with tenant_session(world.org_a, None, role) as s:
        assert (await s.execute(text("SHOW plan_cache_mode"))).scalar_one() == "force_custom_plan"
        assert (await s.execute(text("SHOW jit"))).scalar_one() == "off"
