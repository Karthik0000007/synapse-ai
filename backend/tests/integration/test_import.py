"""Idempotent import (PLAN.md Task 4)."""

import asyncio
import multiprocessing
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.db.session import tenant_session
from synapse.ingestion.connector import SourceItem
from synapse.ingestion.importer import import_item
from synapse.ingestion.jobs import create_job, requeue_stale, run_job
from synapse.ingestion.markdown import MarkdownConnector
from tests.db_helpers import reset_database
from tests.integration.fakes import ListConnector, crash_child, make_item, numbered_items


class Tenant:
    def __init__(self, org_id: UUID, repo_id: UUID) -> None:
        self.org_id = org_id
        self.repo_id = repo_id
        self.enqueued: list[UUID] = []

    def enqueue(self, document_id: UUID) -> None:
        self.enqueued.append(document_id)

    async def import_(self, item: SourceItem) -> str:
        async with tenant_session(self.org_id, None, "worker") as s:
            return await import_item(s, self.repo_id, item, enqueue_extraction=self.enqueue)


async def _new_tenant(owner_engine: AsyncEngine, name: str = "Org") -> Tenant:
    org, repo = uuid.uuid4(), uuid.uuid4()
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO organizations (id, name) VALUES (:o, :n)"), {"o": org, "n": name}
        )
        await conn.execute(
            text(
                "INSERT INTO repositories (id, organization_id, provider, external_id, "
                "processing_purpose) VALUES (:r, :o, 'upload', 'local/docs', 'test')"
            ),
            {"r": repo, "o": org},
        )
    return Tenant(org, repo)


@pytest.fixture
async def tenant(owner_engine: AsyncEngine) -> Tenant:
    await reset_database(owner_engine)
    return await _new_tenant(owner_engine)


async def _snapshot(owner_engine: AsyncEngine) -> dict[str, list[tuple[object, ...]]]:
    queries = {
        "documents": "SELECT id, external_key, checksum FROM source_documents ORDER BY id",
        "chunks": "SELECT id, document_id, ordinal FROM document_chunks ORDER BY id",
        "postings": "SELECT chunk_id, term, tf FROM term_postings ORDER BY chunk_id, term",
    }
    async with owner_engine.connect() as conn:
        return {k: [tuple(r) for r in await conn.execute(text(q))] for k, q in queries.items()}


async def _add_approved_decision(
    owner_engine: AsyncEngine, tenant: Tenant, document_id: UUID, raw: str, quote: str
) -> UUID:
    start = raw.index(quote)
    decision, statement = uuid.uuid4(), uuid.uuid4()
    params = {
        "x": decision, "s": statement, "o": tenant.org_id, "d": document_id,
        "start": start, "end": start + len(quote), "q": quote,
    }  # fmt: skip
    async with owner_engine.begin() as conn:
        for sql in (
            "INSERT INTO graph_nodes (id, organization_id, node_type) VALUES (:x, :o, 'decision')",
            "INSERT INTO decisions (id, organization_id, title, status, rationale_status, "
            " review_status, confidence, extractor_version) "
            "VALUES (:x, :o, 'Use PostgreSQL', 'accepted', 'explicit', 'approved', 0.9, 't')",
            "INSERT INTO decision_statements (id, organization_id, decision_id, kind, body, "
            " provenance) VALUES (:s, :o, :x, 'rationale', 'Durability', 'explicit')",
            "INSERT INTO decision_evidence (organization_id, decision_id, statement_id, "
            " document_id, start_offset, end_offset, quote) "
            "VALUES (:o, :x, NULL, :d, :start, :end, :q), (:o, :x, :s, :d, :start, :end, :q)",
        ):
            await conn.execute(text(sql), {k: v for k, v in params.items() if f":{k}" in sql})
    return decision


async def _document_id(owner_engine: AsyncEngine, key: str) -> UUID:
    async with owner_engine.connect() as conn:
        return (
            await conn.execute(
                text("SELECT id FROM source_documents WHERE external_key = :k"), {"k": key}
            )
        ).scalar_one()


# ------------------------------------------------------------------ tests


async def test_replay_is_noop(tenant: Tenant, owner_engine: AsyncEngine, tmp_path: Path) -> None:
    (tmp_path / "adr").mkdir()
    (tmp_path / "adr" / "0001-use-postgres.md").write_text(
        "# ADR 1: PostgreSQL\n\n監査ログにPostgreSQLを採用した。\n", encoding="utf-8"
    )
    (tmp_path / "guide.md").write_bytes(b"# Guide\r\n\r\nWindows line endings.\r\n")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "n.md").write_text("Plain notes without a heading.", "utf-8")
    connector = MarkdownConnector(tmp_path)

    job1 = await create_job(tenant.org_id, tenant.repo_id, "replay-1")
    first = await run_job(job1, tenant.org_id, connector, enqueue_extraction=tenant.enqueue)
    snap1 = await _snapshot(owner_engine)

    job2 = await create_job(tenant.org_id, tenant.repo_id, "replay-2")
    second = await run_job(job2, tenant.org_id, connector, enqueue_extraction=tenant.enqueue)
    snap2 = await _snapshot(owner_engine)

    assert (first.created, first.updated, first.unchanged) == (3, 0, 0)
    assert (second.created, second.updated, second.unchanged) == (0, 0, 3)
    assert first.state == second.state == "succeeded"
    assert snap1 == snap2
    assert len(snap1["documents"]) == 3
    assert snap1["chunks"]
    assert snap1["postings"]
    async with owner_engine.connect() as conn:
        raw = (
            await conn.execute(text("SELECT raw_content FROM source_documents WHERE title='Guide'"))
        ).scalar_one()
        types = dict(
            (
                await conn.execute(text("SELECT external_key, source_type FROM source_documents"))
            ).all()
        )
    assert "\r" not in raw
    assert types == {"adr/0001-use-postgres.md": "adr", "guide.md": "markdown",
                     "notes/n.md": "markdown"}  # fmt: skip


async def test_same_idempotency_key_reuses_job(tenant: Tenant) -> None:
    a = await create_job(tenant.org_id, tenant.repo_id, "delivery-123")
    b = await create_job(tenant.org_id, tenant.repo_id, "delivery-123")
    assert a == b


async def test_concurrent_import(tenant: Tenant, owner_engine: AsyncEngine) -> None:
    item = make_item("docs/race.md", "# Race\n\nTwo workers import this at once.\n")

    async def other_worker() -> str:
        return await tenant.import_(item)

    async with tenant_session(tenant.org_id, None, "worker") as s1:
        first = await import_item(s1, tenant.repo_id, item, enqueue_extraction=tenant.enqueue)
        second_task = asyncio.create_task(other_worker())
        await asyncio.sleep(0.5)
        assert not second_task.done(), "second import should wait for the first transaction"
    second = await second_task

    assert {first, second} == {"created", "unchanged"}
    async with owner_engine.connect() as conn:
        n = (await conn.execute(text("SELECT count(*) FROM source_documents"))).scalar_one()
        dup = (
            await conn.execute(
                text(
                    "SELECT count(*) - count(DISTINCT (document_id, ordinal)) FROM document_chunks"
                )
            )
        ).scalar_one()
    assert n == 1
    assert dup == 0


QUOTE = "PostgreSQLを監査ログの保存先として採用した"
V1 = f"# 監査ログ\n\n{QUOTE}。理由は耐久性である。\n"


async def test_edit_reanchors_evidence(tenant: Tenant, owner_engine: AsyncEngine) -> None:
    assert await tenant.import_(make_item("adr/1.md", V1)) == "created"
    doc = await _document_id(owner_engine, "adr/1.md")
    decision = await _add_approved_decision(owner_engine, tenant, doc, V1, QUOTE)

    v2 = "# 監査ログ\n\n## 背景\n\n新しい段落を上に追加した。😀𠮷\n\n" + V1.split("\n\n", 1)[1]
    assert await tenant.import_(make_item("adr/1.md", v2)) == "updated"

    async with owner_engine.connect() as conn:
        status = (
            await conn.execute(
                text("SELECT review_status FROM decisions WHERE id = :x"), {"x": decision}
            )
        ).scalar_one()
        raw = (
            await conn.execute(
                text("SELECT raw_content FROM source_documents WHERE id = :d"), {"d": doc}
            )
        ).scalar_one()
        spans = (
            await conn.execute(
                text("SELECT start_offset, end_offset, quote FROM decision_evidence "
                     "WHERE decision_id = :x"),
                {"x": decision},
            )
        ).all()  # fmt: skip
    assert status == "approved"
    assert len(spans) == 2
    for start, end, quote in spans:
        assert raw[start:end] == quote
        assert start > V1.index(QUOTE)


@pytest.mark.parametrize(
    "v2",
    [
        pytest.param("# 監査ログ\n\nMySQLを採用した。\n", id="quote_removed"),
        pytest.param(V1 + "\n## 再掲\n\n" + QUOTE + "。\n", id="quote_duplicated"),
    ],
)
async def test_edit_removing_or_duplicating_quote(
    tenant: Tenant, owner_engine: AsyncEngine, v2: str
) -> None:
    await tenant.import_(make_item("adr/1.md", V1))
    doc = await _document_id(owner_engine, "adr/1.md")
    decision = await _add_approved_decision(owner_engine, tenant, doc, V1, QUOTE)
    tenant.enqueued.clear()

    assert await tenant.import_(make_item("adr/1.md", v2)) == "updated"

    async with owner_engine.connect() as conn:
        left = (
            await conn.execute(
                text("SELECT count(*) FROM graph_nodes WHERE id = :x"), {"x": decision}
            )
        ).scalar_one()
        audit = (
            await conn.execute(
                text("SELECT action, resource_type, actor_id FROM audit_logs "
                     "WHERE resource_id = :x"),
                {"x": decision},
            )
        ).all()  # fmt: skip
    assert left == 0
    assert audit == [("decision.invalidated", "decision", None)]
    assert tenant.enqueued == [doc]


async def test_personal_data_redacted(tenant: Tenant, owner_engine: AsyncEngine) -> None:
    content = (
        "# Review\n\nPing @octocat or mail a@b.co. Thanks @octocat! Also @hubot-2.\n"
        "Install @types/node; not-an-email@; user@example.com\n"
    )
    await tenant.import_(make_item("issue:1", content, title="Question from @octocat"))
    await tenant.import_(make_item("issue:2", "LGTM @octocat"))
    other = await _new_tenant(owner_engine, "Other")
    await other.import_(make_item("issue:1", "LGTM @octocat"))

    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text("SELECT organization_id, external_key, title, raw_content "
                     "FROM source_documents")
            )
        ).all()  # fmt: skip
        chunk_text = " ".join(
            r[0] for r in await conn.execute(text("SELECT content FROM document_chunks"))
        )
    everything = " ".join(f"{r.title} {r.raw_content}" for r in rows) + chunk_text
    for secret in ("a@b.co", "user@example.com", "@octocat", "@hubot-2"):
        assert secret not in everything

    by_key = {(r.organization_id, r.external_key): r for r in rows}
    doc1 = by_key[(tenant.org_id, "issue:1")]
    pseudonyms = [w for w in doc1.raw_content.replace("!", " ").replace(".", " ").split()
                  if w.startswith("@user-")]  # fmt: skip
    assert len(pseudonyms) == 3
    assert pseudonyms[0] == pseudonyms[1] != pseudonyms[2]  # same handle, same pseudonym
    assert pseudonyms[0] in doc1.title
    assert pseudonyms[0] in by_key[(tenant.org_id, "issue:2")].raw_content
    assert pseudonyms[0] not in by_key[(other.org_id, "issue:1")].raw_content  # per-org key
    assert "@types/node" in doc1.raw_content  # a package scope is not a person


@pytest.mark.slow
async def test_crash_is_recoverable(tenant: Tenant, owner_engine: AsyncEngine) -> None:
    n = 20
    job = await create_job(tenant.org_id, tenant.repo_id, "crash")
    ctx = multiprocessing.get_context("spawn")
    child = ctx.Process(target=crash_child, args=(str(tenant.org_id), str(job), n, 0.3))
    child.start()
    try:
        deadline = time.monotonic() + 60
        seen = 0
        while seen < 5:
            assert time.monotonic() < deadline, "child made no progress"
            assert child.is_alive(), "child exited early"
            await asyncio.sleep(0.2)
            async with owner_engine.connect() as conn:
                seen = (
                    await conn.execute(
                        text("SELECT documents_seen FROM ingestion_jobs WHERE id = :j"), {"j": job}
                    )
                ).scalar_one()
    finally:
        child.kill()  # SIGKILL / TerminateProcess: no cleanup runs in the child
        child.join(10)

    async with owner_engine.connect() as conn:
        state, partial_docs = (
            await conn.execute(
                text("SELECT state, (SELECT count(*) FROM source_documents) "
                     "FROM ingestion_jobs WHERE id = :j"),
                {"j": job},
            )
        ).one()  # fmt: skip
    assert state == "running"
    assert 5 <= partial_docs < n

    # Not stale yet: nothing happens.
    assert await requeue_stale(datetime.now(UTC)) == []
    # Five minutes later the heartbeat is stale and the job is queued again.
    requeued = await requeue_stale(datetime.now(UTC) + timedelta(minutes=6))
    assert requeued == [(job, tenant.org_id, "queued")]

    report = await run_job(
        job, tenant.org_id, ListConnector(numbered_items(n)), enqueue_extraction=tenant.enqueue
    )
    assert report.state == "succeeded"
    assert report.created == n - partial_docs
    assert report.unchanged == partial_docs
    async with owner_engine.connect() as conn:
        docs, keys, attempts = (
            await conn.execute(
                text("SELECT count(*), count(DISTINCT external_key), "
                     "(SELECT attempts FROM ingestion_jobs WHERE id = :j) FROM source_documents"),
                {"j": job},
            )
        ).one()  # fmt: skip
    assert docs == keys == n
    assert attempts == 2


async def test_job_fails_after_three_attempts(tenant: Tenant, owner_engine: AsyncEngine) -> None:
    job = await create_job(tenant.org_id, tenant.repo_id, "doomed")
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE ingestion_jobs SET state = 'running', attempts = 3, "
                 "heartbeat_at = now() - interval '10 minutes' WHERE id = :j"),
            {"j": job},
        )  # fmt: skip
    assert await requeue_stale(datetime.now(UTC)) == [(job, tenant.org_id, "failed")]


async def test_a_claimed_job_cannot_run_twice(tenant: Tenant) -> None:
    job = await create_job(tenant.org_id, tenant.repo_id, "once")
    await run_job(job, tenant.org_id, ListConnector(numbered_items(1)), enqueue_extraction=print)
    again = await run_job(
        job, tenant.org_id, ListConnector(numbered_items(1)), enqueue_extraction=print
    )
    assert again.state == "not_claimed"


async def test_connector_resource_failures_make_job_partial(tenant: Tenant) -> None:
    connector = ListConnector(numbered_items(2))
    connector.failures.append("github_404")
    job = await create_job(tenant.org_id, tenant.repo_id, "partial")
    report = await run_job(job, tenant.org_id, connector, enqueue_extraction=tenant.enqueue)
    assert report.state == "partial"
    assert report.created == 2
