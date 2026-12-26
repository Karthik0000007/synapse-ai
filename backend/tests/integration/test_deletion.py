"""Deletion and retention: count the rows of every table before and after."""

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import redis.asyncio as aioredis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from typer.testing import CliRunner

from synapse.admin import app
from synapse.api.sessions import SessionStore
from synapse.config import Settings
from synapse.db.session import tenant_session
from synapse.ingestion.importer import import_item
from synapse.ingestion.jobs import create_job, requeue_stale, run_job
from synapse.knowledge.deletion import delete_document, delete_expired, retention_sweep
from synapse.knowledge.errors import Forbidden, NotFound
from synapse.knowledge.review import approve, supersede
from synapse.llm.cache import purge_cache
from tests.db_helpers import ALL_TABLES
from tests.integration.fakes import ListConnector, make_item
from tests.integration.test_review import new_decision, reviewers  # noqa: F401 (fixture)
from tests.security.conftest import World, world  # noqa: F401 (fixture)


async def counts(owner_engine: AsyncEngine, org: UUID | None = None) -> dict[str, int]:
    """Rows per table: all of them, or those of one organisation."""
    async with owner_engine.connect() as conn:
        scoped = {
            row[0]
            for row in await conn.execute(
                text("SELECT table_name FROM information_schema.columns "
                     "WHERE table_schema = 'public' AND column_name = 'organization_id'")
            )
        }  # fmt: skip
        result = {}
        for table in ALL_TABLES:
            if org is None:
                query, params = f"SELECT count(*) FROM {table}", {}
            elif table in scoped:
                query = f"SELECT count(*) FROM {table} WHERE organization_id = :o"
                params = {"o": org}
            else:
                continue
            result[table] = (await conn.execute(text(query), params)).scalar_one()
    return result


@pytest.fixture
async def admins(reviewers: World, owner_engine: AsyncEngine) -> World:
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE memberships SET role = 'admin' WHERE user_id = :b"),
                           {"b": reviewers.ben})  # fmt: skip
    return reviewers


async def test_deleting_a_document_leaves_nothing_behind(
    admins: World, owner_engine: AsyncEngine
) -> None:
    w = admins
    before = await counts(owner_engine)
    async with tenant_session(w.org_a, w.ben, "app") as s:
        await delete_document(s, w.d2)
    after = await counts(owner_engine)
    changed = {t: after[t] - before[t] for t in before if after[t] != before[t]}
    # X2 rests on D1 and D2. It goes with D2, and so do its evidence in D1 and its entity.
    assert changed == {
        "source_documents": -1, "document_acl": -1, "document_chunks": -1, "term_postings": -1,
        "embeddings": -1, "decisions": -1, "decision_statements": -1, "decision_evidence": -3,
        "relationships": -1, "entities": -1, "graph_nodes": -2,
        "document_tombstones": 1, "audit_logs": 1,
    }  # fmt: skip


async def test_only_an_admin_who_can_read_it_may_delete(admins: World) -> None:
    w = admins
    with pytest.raises(Forbidden):
        async with tenant_session(w.org_a, w.ana, "app") as s:
            await delete_document(s, w.d1)
    for hidden in (w.db1, uuid4()):  # another organisation's, and one that does not exist
        with pytest.raises(NotFound):
            async with tenant_session(w.org_a, w.ben, "app") as s:
                await delete_document(s, hidden)


async def test_deleted_document_does_not_return(admins: World, owner_engine: AsyncEngine) -> None:
    w = admins
    item = make_item("docs/d1.md", "We chose PostgreSQL for the audit log.")
    async with tenant_session(w.org_a, w.ben, "app") as s:
        await delete_document(s, w.d1)
    for _ in range(2):
        async with tenant_session(w.org_a, None, "worker") as s:
            assert await import_item(s, w.repo_a, item, enqueue_extraction=print) == "skipped"
    job = await create_job(w.org_a, w.repo_a, "after-deletion")
    report = await run_job(job, w.org_a, ListConnector([item]), enqueue_extraction=print)
    assert (report.state, report.skipped, report.created) == ("succeeded", 1, 0)
    async with owner_engine.connect() as conn:
        stored = (
            await conn.execute(text("SELECT t::text FROM document_tombstones t"))
        ).scalar_one()
    assert "docs/" not in stored and ".md" not in stored  # not the path "docs/d1.md"
    assert "docs" not in stored


async def test_the_replaced_decision_becomes_valid_again(
    admins: World, owner_engine: AsyncEngine
) -> None:
    w = admins
    async with tenant_session(w.org_a, w.ben, "app") as s:
        await approve(s, w.x1, 1)
    newer = await new_decision(w, w.d2, "Payroll ")
    async with tenant_session(w.org_a, w.ben, "app") as s:
        await supersede(s, newer, w.x1, 2)
    async with tenant_session(w.org_a, w.ben, "app") as s:
        await delete_document(s, w.d2)
    async with owner_engine.connect() as conn:
        status = await conn.execute(text("SELECT status FROM decisions WHERE id=:x"), {"x": w.x1})
        assert status.scalar_one() == "accepted"


async def test_retention(admins: World, owner_engine: AsyncEngine) -> None:
    w = admins
    now = datetime.now(UTC)
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE organizations SET retention_days = 30 WHERE id = :o"),
                           {"o": w.org_a})  # fmt: skip
        await conn.execute(text("UPDATE source_documents SET ingested_at = :t WHERE id = :d"),
                           {"t": now - timedelta(days=31), "d": w.d2})  # fmt: skip
        await conn.execute(text("UPDATE source_documents SET ingested_at = :t WHERE id = :d"),
                           {"t": now - timedelta(days=999), "d": w.db1})  # fmt: skip
    async with tenant_session(w.org_a, None, "worker") as s:
        assert await delete_expired(s, now - timedelta(days=60)) == 0
    assert await retention_sweep(now) == 1  # organisation B keeps its documents
    async with owner_engine.connect() as conn:
        left = await conn.execute(text("SELECT id FROM source_documents"))
        assert set(left.scalars()) == {w.d1, w.db1}
        actors = await conn.execute(
            text("SELECT actor_id FROM audit_logs WHERE action = 'document.expired'")
        )
        assert actors.scalars().all() == [None]


async def test_deleting_an_organisation(
    admins: World, owner_engine: AsyncEngine, settings: Settings
) -> None:
    w = admins
    other = await counts(owner_engine, w.org_b)
    redis = aioredis.from_url(settings.redis_url)
    store = SessionStore(redis)
    ana, chika = await store.create(w.ana, w.org_a), await store.create(w.chika, w.org_b)

    def run(*args: str) -> int:
        return CliRunner().invoke(app, ["delete-org", "--org", str(w.org_a), *args]).exit_code

    assert await asyncio.to_thread(run, "--confirm", "Wrong name") != 0
    assert await asyncio.to_thread(run, "--confirm", "Org A") == 0
    assert set((await counts(owner_engine, w.org_a)).values()) == {0}
    assert await counts(owner_engine, w.org_b) == other
    async with owner_engine.connect() as conn:
        users = (await conn.execute(text("SELECT id FROM users"))).scalars().all()
        orgs = (await conn.execute(text("SELECT id FROM organizations"))).scalars().all()
    assert (list(users), list(orgs)) == ([w.chika], [w.org_b])
    assert await store.get(ana.token) is None
    assert await store.get(chika.token) is not None
    await store.delete_user(w.chika)
    await redis.aclose()


def test_cache_purge(tmp_path: Path) -> None:
    entry = tmp_path / "ab" / "abcd.json"
    entry.parent.mkdir()
    entry.write_text("{}")
    (tmp_path / "keep.txt").write_text("not ours")
    assert purge_cache(tmp_path, older_than_days=30) == 0
    assert purge_cache(tmp_path) == 1
    assert [p.name for p in tmp_path.rglob("*") if p.is_file()] == ["keep.txt"]
    assert purge_cache(tmp_path / "missing") == 0


async def test_queued_job_is_sent_again_if_its_message_was_lost(admins: World) -> None:
    """Redis keeps nothing on disk. After it restarts, PostgreSQL still knows the job."""
    job = await create_job(admins.org_b, admins.repo_b, "lost")
    now = datetime.now(UTC)
    ours = [x for x in await requeue_stale(now) if x[0] == job]
    assert ours == []
    ours = [x for x in await requeue_stale(now + timedelta(minutes=6)) if x[0] == job]
    assert ours == [(job, admins.org_b, "queued")]


async def test_restoring_an_old_backup_does_not_bring_deleted_documents_back(
    admins: World, owner_engine: AsyncEngine
) -> None:
    """The backup is older than the deletion. Afterwards the exported deletions are applied."""
    w = admins
    async with owner_engine.connect() as conn:
        key, repo = (
            await conn.execute(
                text("SELECT external_key, repository_id FROM source_documents WHERE id = :d"),
                {"d": w.d1},
            )
        ).one()
    async with tenant_session(w.org_a, w.ben, "app") as s:
        await delete_document(s, w.d1)
    runner = CliRunner()
    exported = await asyncio.to_thread(runner.invoke, app, ["export-deletions"])
    assert exported.exit_code == 0, exported.output
    assert key not in exported.output  # hashes only

    # What a restore does: the document is back, and nobody remembers the deletion.
    async with owner_engine.begin() as conn:
        await conn.execute(text("DELETE FROM document_tombstones"))
        await conn.execute(
            text("INSERT INTO source_documents (organization_id, repository_id, source_type, "
                 "external_key, url, title, raw_content, checksum, language) "
                 "VALUES (:o, :r, 'markdown', :k, 'https://example.test', 't', 'x', 'x', 'en')"),
            {"o": w.org_a, "r": repo, "k": key},
        )  # fmt: skip
        extra = (
            await conn.execute(
                text("INSERT INTO organizations (name) VALUES ('gone') RETURNING id")
            )
        ).scalar_one()

    applied = await asyncio.to_thread(
        lambda: runner.invoke(app, ["apply-deletions"], input=exported.output)
    )
    assert applied.exit_code == 0, applied.output
    assert "documents deleted again: 1" in applied.output
    assert f"delete-org --org {extra}" in applied.output  # reported, never deleted by itself
    async with owner_engine.connect() as conn:
        left = await conn.execute(
            text("SELECT count(*) FROM source_documents WHERE external_key = :k "
                 "AND repository_id = :r"), {"k": key, "r": repo},
        )  # fmt: skip
        assert left.scalar_one() == 0
        remembered = await conn.execute(text("SELECT count(*) FROM document_tombstones"))
        assert remembered.scalar_one() == 1
