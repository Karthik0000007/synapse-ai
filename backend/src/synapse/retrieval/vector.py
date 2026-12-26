"""R2: nearest neighbours by cosine distance, with an exact scan.

An exact scan returns the true nearest neighbours and respects row-level security without
special care. An approximate index (HNSW) filters after searching, so a small tenant could
get fewer than k results. Add one only when the measured p95 needs it.
"""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.retrieval.types import Embedder, Hit
from synapse.text.context import with_context


def _literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.7g}" for x in vector) + "]"


async def find_model(session: AsyncSession, embedder: Embedder) -> int | None:
    model_id: int | None = (
        await session.execute(
            text("SELECT id FROM embedding_models WHERE name = :n AND revision = :r"),
            {"n": embedder.name, "r": embedder.revision},
        )
    ).scalar_one_or_none()
    return model_id


async def register_model(session: AsyncSession, embedder: Embedder) -> int:
    found = await find_model(session, embedder)
    if found is not None:
        return found
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext('embedding_models'))"))
    await session.execute(
        text(
            "INSERT INTO embedding_models (id, name, revision, dimension) "
            "SELECT coalesce(max(id), 0) + 1, :n, :r, :d FROM embedding_models "
            "ON CONFLICT (name, revision) DO NOTHING"
        ),
        {"n": embedder.name, "r": embedder.revision, "d": embedder.dimension},
    )
    model_id = await find_model(session, embedder)
    if model_id is None:
        raise RuntimeError("embedding model was not registered")
    return model_id


async def missing_chunks(
    session: AsyncSession, model_id: int, *, document_id: UUID | None = None, limit: int = 32
) -> list[tuple[UUID, str]]:
    """Ids, and the texts to encode."""
    rows = await session.execute(
        text(
            "SELECT c.id, d.title, c.heading_path, c.content FROM document_chunks c "
            "JOIN source_documents d ON d.id = c.document_id WHERE NOT EXISTS "
            "(SELECT 1 FROM embeddings e WHERE e.chunk_id = c.id AND e.model_id = :m) "
            "AND (CAST(:d AS uuid) IS NULL OR c.document_id = :d) ORDER BY c.id LIMIT :n"
        ),
        {"m": model_id, "d": document_id, "n": limit},
    )
    return [(i, with_context(title, path, content)) for i, title, path, content in rows]


async def store_embeddings(
    session: AsyncSession, model_id: int, items: Sequence[tuple[UUID, Sequence[float]]]
) -> None:
    if items:
        # A chunk deleted meanwhile is skipped instead of failing the whole batch.
        await session.execute(
            text(
                "INSERT INTO embeddings (organization_id, chunk_id, model_id, embedding) "
                "SELECT organization_id, id, :m, CAST(:v AS vector) FROM document_chunks "
                "WHERE id = :c ON CONFLICT DO NOTHING"
            ),
            [{"m": model_id, "c": chunk_id, "v": _literal(v)} for chunk_id, v in items],
        )


async def vector_search(
    session: AsyncSession, query_vector: Sequence[float], model_id: int, k: int
) -> list[Hit]:
    rows = await session.execute(
        text(
            "SELECT chunk_id, (1 - (embedding <=> CAST(:q AS vector)))::float8 AS score "
            "FROM embeddings WHERE model_id = :m "
            "ORDER BY embedding <=> CAST(:q AS vector), chunk_id LIMIT :k"
        ),
        {"q": _literal(query_vector), "m": model_id, "k": k},
    )
    return [Hit(chunk_id, score) for chunk_id, score in rows]
