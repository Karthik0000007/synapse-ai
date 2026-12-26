"""BM25, vectors, fusion and graph expansion."""

import math
from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.db.session import tenant_session
from synapse.ingestion.importer import import_item, reindex
from synapse.knowledge.review import supersede
from synapse.retrieval.bm25 import bm25_search
from synapse.retrieval.expansion import FoundDecision, expand
from synapse.retrieval.fulltext import fulltext_search
from synapse.retrieval.pipeline import retrieve
from synapse.retrieval.vector import missing_chunks, register_model, store_embeddings, vector_search
from synapse.text.terms import search_terms
from tests.integration.fakes import make_item
from tests.integration.test_extraction import Org, org  # noqa: F401 (fixture)
from tests.integration.test_review import new_decision, reviewers  # noqa: F401 (fixture)
from tests.security.conftest import World, world  # noqa: F401 (fixture)

TEXTS = {
    "a.md": "監査ログの保存先はPostgreSQLとする。監査は年に一度行う。",
    "b.md": "荷物検索はPostgreSQLの全文検索を使う。",
    "c.md": "The driver app shows a map.",
}


async def load(o: Org, texts: dict[str, str]) -> dict[UUID, str]:
    async with tenant_session(o.id, None, "worker") as s:
        for key, body in texts.items():
            await import_item(s, o.repo, make_item(key, body), enqueue_extraction=lambda _d: None)
        rows = await s.execute(
            text("SELECT c.id, d.external_key FROM document_chunks c "
                 "JOIN source_documents d ON d.id = c.document_id")
        )  # fmt: skip
        return {chunk: key for chunk, key in rows}


async def test_bm25_matches_a_hand_calculation(org: Org) -> None:
    keys = await load(org, TEXTS)
    async with tenant_session(org.id, None, "worker") as s:
        hits = await bm25_search(s, "監査ログのPostgreSQL", 10)

    # The title (here the file name) is indexed with every chunk.
    terms = {key: search_terms(f"{key}\n{body}") for key, body in TEXTS.items()}
    average = sum(len(t) for t in terms.values()) / 3
    expected = {}
    for key, words in terms.items():
        score = 0.0
        for term in set(search_terms("監査ログのPostgreSQL")):
            df = sum(term in t for t in terms.values())
            tf = words.count(term)
            if tf:
                idf = math.log(1 + (3 - df + 0.5) / (df + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * len(words) / average))
        if score:
            expected[key] = score
    assert set(expected) == {"a.md", "b.md"}
    assert {keys[h.chunk_id]: h.score for h in hits} == pytest.approx(expected, abs=1e-6)
    assert keys[hits[0].chunk_id] == "a.md"


@pytest.mark.parametrize("query", ["", "のはがをに", "、。!?"])
async def test_query_without_content_words_finds_nothing(org: Org, query: str) -> None:
    await load(org, TEXTS)
    async with tenant_session(org.id, None, "worker") as s:
        assert await bm25_search(s, query, 10) == []
        assert await fulltext_search(s, "、。!?", 10) == []


async def test_japanese_needs_tokenisation(org: Org) -> None:
    """Why R0 is only a baseline: the same question finds nothing without Sudachi."""
    keys = await load(org, TEXTS)
    question = "監査ログはどこに保存しますか"
    async with tenant_session(org.id, None, "worker") as s:
        assert await fulltext_search(s, question, 10) == []
        assert keys[(await bm25_search(s, question, 10))[0].chunk_id] == "a.md"
        assert keys[(await fulltext_search(s, "driver map", 10))[0].chunk_id] == "c.md"


async def test_hidden_documents_do_not_change_what_others_see(
    world: World,
    owner_engine: AsyncEngine,
) -> None:
    async with owner_engine.begin() as conn:  # both chunks now contain the term
        await conn.execute(
            text("INSERT INTO term_postings VALUES (:o, :c, :t, 1), (:o, :d, :t, 1)"),
            {"o": world.org_a, "c": world.c1, "d": world.c2, "t": search_terms("監査")[0]},
        )

    async def scores(user: UUID, query: str) -> dict[UUID, float]:
        async with tenant_session(world.org_a, user, "app") as s:
            return {h.chunk_id: h.score for h in await bm25_search(s, query, 10)}

    assert set(await scores(world.ben, "監査")) == {world.c1, world.c2}
    ana = await scores(world.ana, "監査")
    assert set(ana) == {world.c1}
    assert await scores(world.ana, "secret-pay") == {}
    # Exactly what ana would get if the restricted document did not exist (N = 1, df = 1).
    assert ana[world.c1] == pytest.approx(math.log(1 + 0.5 / 1.5) * 2.2 / 2.2)


class ToyEmbedder:
    """Two dimensions: how much the text is about audits, and about parcels."""

    name, revision, dimension = "toy", "1", 2

    def _vector(self, value: str) -> list[float]:
        return [value.count("監査") + 0.01, value.count("荷物") + value.count("parcel") + 0.01]

    def encode_query(self, value: str) -> list[float]:
        return self._vector(value)

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]


async def embed_all(org_id: UUID) -> int:
    embedder = ToyEmbedder()
    async with tenant_session(org_id, None, "worker") as s:
        model = await register_model(s, embedder)
        chunks = await missing_chunks(s, model)
        vectors = embedder.encode_documents([c for _, c in chunks])
        await store_embeddings(s, model, list(zip([i for i, _ in chunks], vectors, strict=True)))
        assert await register_model(s, embedder) == model
        assert await missing_chunks(s, model) == []
        return model


async def test_vector_search_and_fusion(org: Org) -> None:
    keys = await load(org, TEXTS)
    model = await embed_all(org.id)
    async with tenant_session(org.id, None, "worker") as s:
        hits = await vector_search(s, [0.0, 1.0], model, 3)
        assert keys[hits[0].chunk_id] == "b.md"
        # "parcel" is in no document, so only the vectors can find the Japanese one.
        assert (await retrieve(s, "parcel", "R1")).chunks == []
        fused = await retrieve(s, "parcel", "R3", embedder=ToyEmbedder())
        assert keys[fused.chunks[0].chunk_id] == "b.md"
        with pytest.raises(ValueError, match="embedding model"):
            await retrieve(s, "parcel", "R3")


async def _approve_edges(w: World) -> None:
    async with tenant_session(w.org_a, None, "worker") as s:
        await s.execute(text("UPDATE relationships SET review_status = 'approved'"))
        await s.execute(text("UPDATE decisions SET review_status = 'approved'"))


async def test_superseded_decision_arrives_with_its_replacement(reviewers: World) -> None:
    w = reviewers
    await _approve_edges(w)
    newer, newest = await new_decision(w, w.d1), await new_decision(w, w.d1)
    async with tenant_session(w.org_a, w.ana, "app") as s:
        await supersede(s, newer, w.x1, 1)
        await supersede(s, newest, newer, 1)
        found = await expand(s, [FoundDecision(w.x1, "passage", None)])
        assert [(f.decision_id, f.path, f.via) for f in found] == [
            (w.x1, "passage", None), (newer, "replaced_by", w.x1), (newest, "replaced_by", newer)
        ]  # fmt: skip
        back = await expand(s, [FoundDecision(newest, "passage", None)])
        assert [f.path for f in back] == ["passage", "replaces", "replaces"]
        one = await expand(s, [FoundDecision(w.x1, "passage", None)], limit=1)
        assert [f.decision_id for f in one] == [w.x1, newer]


async def test_expansion_cannot_reach_a_restricted_decision(reviewers: World) -> None:
    w = reviewers
    await _approve_edges(w)
    async with tenant_session(w.org_a, None, "worker") as s:  # X1 and X2 now share an entity
        await s.execute(
            text("INSERT INTO relationships (organization_id, source_node_id, target_node_id, "
                 "relationship_type, provenance, review_status) "
                 "VALUES (:o, :x, :e, 'AFFECTS', 'explicit', 'approved')"),
            {"o": w.org_a, "x": w.x2, "e": w.e_public},
        )  # fmt: skip

    async def reached(user: UUID) -> list[Any]:
        async with tenant_session(w.org_a, user, "app") as s:
            result = await retrieve(s, "postgresql", "R1")
            return [f.decision_id for f in await expand(s, result.decisions)]

    assert await reached(w.ana) == [w.x1]
    assert set(await reached(w.ben)) == {w.x1, w.x2}


async def test_unapproved_decisions_are_never_returned(world: World) -> None:
    async with tenant_session(world.org_a, world.ben, "app") as s:
        result = await retrieve(s, "postgresql", "R1")
        assert result.chunks
        assert result.decisions == []


SECTIONED = """# 監査ログの保存先

## 決定

PostgreSQLへ移行する。

## 理由

同じトランザクションで記録できるためである。
"""


async def test_a_section_is_found_by_the_title_of_its_document(org: Org) -> None:
    """A section headed 理由 rarely says what it is the reason for."""
    await load(org, {"b.md": TEXTS["b.md"]})
    async with tenant_session(org.id, None, "worker") as s:
        item = make_item("adr/1.md", SECTIONED, title="監査ログの保存先")
        await import_item(s, org.repo, item, enqueue_extraction=lambda _d: None)
        found = await retrieve(s, "監査ログの保存先の理由", "R1", k=1)
        assert "同じトランザクション" in found.chunks[0].content
        assert found.chunks[0].content.startswith("## 理由")  # the stored text is unchanged
        waiting = {content for _, content in await missing_chunks(s, 1)}
    assert "監査ログの保存先\n## 理由\n\n同じトランザクションで記録できるためである。" in waiting


async def test_a_new_title_and_a_reindex_reach_the_search(org: Org) -> None:
    await load(org, {"a.md": "Text about parcels."})
    async with tenant_session(org.id, None, "worker") as s:
        item = replace(make_item("a.md", "Text about parcels."), title="Zebra")
        assert await import_item(s, org.repo, item, enqueue_extraction=lambda _d: None) == "updated"
        assert len(await bm25_search(s, "zebra", 5)) == 1
        await s.execute(text("DELETE FROM term_postings"))
        assert await bm25_search(s, "zebra", 5) == []
        assert await reindex(s) == 1
        assert len(await bm25_search(s, "zebra", 5)) == 1
