"""What the worker does when something is lost, down or restarted."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from synapse.config import Settings
from synapse.db.session import dispose_engines, tenant_session
from synapse.extraction.pipeline import extract
from synapse.llm.base import ProviderUnavailable
from synapse.llm.fake import FakeLLM
from synapse.retrieval.index import embed_missing
from synapse.worker import tasks
from tests.integration.test_extraction import Org, add, org  # noqa: F401 (fixture)
from tests.integration.test_retrieval import ToyEmbedder


async def test_a_document_whose_extraction_was_lost_is_found_again(org: Org) -> None:
    lost = await add(org, key="docs/lost.md")
    done = await add(org, "# Notes\n\nNothing was decided.\n", key="docs/done.md")
    await extract(org.id, done, client=FakeLLM(lambda *_: {"decisions": []}))
    now = datetime.now(UTC)

    assert await tasks.overdue_extractions(now) == []  # it may still be in the queue
    later = now + tasks.EXTRACTION_OVERDUE + timedelta(minutes=1)
    assert await tasks.overdue_extractions(later) == [(org.id, lost)]

    await add(org, "# Notes\n\nNow something was decided.\n", key="docs/done.md")  # an edit
    assert set(await tasks.overdue_extractions(later)) == {(org.id, lost), (org.id, done)}


async def test_a_provider_that_stays_down_ends_on_the_dashboard(
    org: Org, monkeypatch: pytest.MonkeyPatch
) -> None:  # fmt: skip
    document = await add(org)
    await dispose_engines()  # the task opens its own, in its own event loop
    calls = 0

    async def down(_org: UUID, _document: UUID) -> dict[str, Any]:
        nonlocal calls
        calls += 1
        raise ProviderUnavailable("connection_failed")

    monkeypatch.setattr(tasks, "_extract", down)
    result = await asyncio.to_thread(
        tasks.extract_document.apply, args=(str(org.id), str(document))
    )
    assert result.get()["failed"] == 1
    assert calls == tasks.extract_document.max_retries + 1
    async with tenant_session(org.id, None, "worker") as s:
        row = await s.execute(text("SELECT document_id, state, error_code FROM extraction_runs"))
        assert row.one() == (document, "failed", "connection_failed")


async def test_connections_reopen_after_a_database_restart(org: Org) -> None:
    async with tenant_session(org.id, None, "worker") as s:
        before = (await s.execute(text("SELECT pg_backend_pid()"))).scalar_one()
    other = create_async_engine(Settings().database_url("worker"))
    async with other.connect() as conn:  # a role may close its own connections
        await conn.execute(text("SELECT pg_terminate_backend(:p)"), {"p": before})
    await other.dispose()
    async with tenant_session(org.id, None, "worker") as s:
        assert (await s.execute(text("SELECT pg_backend_pid()"))).scalar_one() != before


class CountingEmbedder(ToyEmbedder):
    def __init__(self) -> None:
        self.seen: list[str] = []

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        self.seen += texts
        return super().encode_documents(texts)


async def test_each_chunk_is_embedded_once(org: Org) -> None:
    await add(org, "# 決済\n\nカードの情報は保存しない。\n", key="docs/a.md")
    embedder = CountingEmbedder()
    first = await embed_missing(org.id, embedder)
    assert first == len(embedder.seen) == 1
    assert await embed_missing(org.id, embedder) == 0

    await add(org, "# 決済\n\nカードの情報を保存する。\n", key="docs/a.md")  # an edit
    assert await embed_missing(org.id, embedder) == 1
    assert "保存する" in embedder.seen[-1]
