"""Runs one retrieval stage. Every stage uses the same code in evaluation and in production."""

import asyncio
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.retrieval.bm25 import bm25_search
from synapse.retrieval.expansion import FoundDecision, decisions_for_chunks, expand
from synapse.retrieval.fulltext import fulltext_search
from synapse.retrieval.rerank import TOP
from synapse.retrieval.rrf import fuse_rrf
from synapse.retrieval.types import Embedder, Hit, Reranker, RetrievalConfig, Stage
from synapse.retrieval.vector import find_model, vector_search


@dataclass(frozen=True, slots=True)
class Chunk:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    source_url: str
    heading_path: str
    start: int
    end: int
    content: str
    score: float


@dataclass(slots=True)
class Retrieved:
    chunks: list[Chunk]
    decisions: list[FoundDecision]
    # The BM25 score of the best chunk. Zero means that no word of the question was found.
    best_bm25: float = 0.0
    best_similarity: float = 0.0  # cosine, of the best vector match
    timings_ms: dict[str, float] = field(default_factory=dict)


async def retrieve(
    session: AsyncSession,
    query: str,
    stage: Stage,
    *,
    k: int = 5,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    config: RetrievalConfig | None = None,
) -> Retrieved:
    """The best `k` chunks, and the approved decisions they lead to."""
    config = config or RetrievalConfig()
    result = Retrieved([], [])
    clock = time.perf_counter

    started = clock()
    lexical: list[Hit] = []
    if stage == "R0":
        lexical = await fulltext_search(session, query, config.depth)
    elif stage != "R2":
        lexical = await bm25_search(session, query, config.depth, k1=config.k1, b=config.b)
        result.best_bm25 = lexical[0].score if lexical else 0.0
    result.timings_ms["lexical"] = (clock() - started) * 1000

    semantic: list[Hit] = []
    if stage not in ("R0", "R1"):
        if embedder is None:
            raise ValueError(f"stage {stage} needs an embedding model")
        started = clock()
        vector = await asyncio.to_thread(embedder.encode_query, query)
        result.timings_ms["encode"] = (clock() - started) * 1000
        started = clock()
        model_id = await find_model(session, embedder)
        if model_id is not None:
            semantic = await vector_search(session, vector, model_id, config.depth)
            result.best_similarity = semantic[0].score if semantic else 0.0
        result.timings_ms["vector"] = (clock() - started) * 1000

    rankings = [[h.chunk_id for h in hits] for hits in (lexical, semantic) if hits]
    ranked = (
        [(h.chunk_id, h.score) for h in (lexical or semantic)]
        if len(rankings) < 2
        else fuse_rrf(rankings, config.rrf_k)
    )

    if stage == "R5" and ranked:
        if reranker is None:
            raise ValueError("stage R5 needs a reranker")
        started = clock()
        candidates = await _load(session, ranked[:TOP])
        scores = await asyncio.to_thread(reranker.scores, query, [c.content for c in candidates])
        order = sorted(zip(scores, candidates, strict=True), key=lambda p: (-p[0], p[1].chunk_id))
        ranked = [(c.chunk_id, score) for score, c in order]
        result.timings_ms["rerank"] = (clock() - started) * 1000

    result.chunks = await _load(session, ranked[:k])
    started = clock()
    result.decisions = await decisions_for_chunks(session, [c.chunk_id for c in result.chunks])
    if stage in ("R4", "R5"):
        result.decisions = await expand(session, result.decisions, limit=config.max_expanded)
    result.timings_ms["graph"] = (clock() - started) * 1000
    return result


async def _load(session: AsyncSession, ranked: Sequence[tuple[UUID, float]]) -> list[Chunk]:
    scores = dict(ranked)
    rows = await session.execute(
        text(
            "SELECT c.id, d.id, d.title, d.url, c.heading_path, c.start_offset, c.end_offset, "
            "c.content FROM document_chunks c JOIN source_documents d ON d.id = c.document_id "
            "WHERE c.id = ANY(:ids)"
        ),
        {"ids": list(scores)},
    )
    found = {
        i: Chunk(i, document, title, url, path, start, end, content, scores[i])
        for i, document, title, url, path, start, end, content in rows
    }
    return [found[i] for i, _ in ranked if i in found]
