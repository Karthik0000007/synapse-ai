"""Computes missing embeddings. Safe to repeat: chunks that have one are skipped."""

import asyncio
from uuid import UUID

from synapse.db.session import tenant_session
from synapse.retrieval.types import Embedder
from synapse.retrieval.vector import missing_chunks, register_model, store_embeddings

BATCH = 32


async def embed_missing(org_id: UUID, embedder: Embedder) -> int:
    done = 0
    async with tenant_session(org_id, None, "worker") as s:
        model_id = await register_model(s, embedder)
    while True:
        async with tenant_session(org_id, None, "worker") as s:
            chunks = await missing_chunks(s, model_id, limit=BATCH)
        if not chunks:
            return done
        vectors = await asyncio.to_thread(embedder.encode_documents, [c for _, c in chunks])
        async with tenant_session(org_id, None, "worker") as s:
            await store_embeddings(
                s, model_id, [(i, v) for (i, _), v in zip(chunks, vectors, strict=True)]
            )
        done += len(chunks)
