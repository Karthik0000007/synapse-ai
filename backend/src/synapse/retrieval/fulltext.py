"""R0: PostgreSQL full-text search with the `simple` configuration.

The baseline. It splits on spaces and punctuation, so a Japanese sentence is one long "word"
and almost nothing matches it. It exists to measure what proper tokenisation gains.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.retrieval.types import Hit

# Any shared word counts (OR). With AND, a question would only match a chunk that repeats it.
_SQL = text("""
WITH q AS (
  SELECT to_tsquery('simple', string_agg(quote_literal(lexeme), ' | ')) AS query
  FROM unnest(to_tsvector('simple', :query))
)
SELECT c.id, ts_rank_cd(to_tsvector('simple', c.content), q.query)::float8 AS score
FROM document_chunks c CROSS JOIN q
WHERE to_tsvector('simple', c.content) @@ q.query
ORDER BY score DESC, c.id LIMIT :k
""")


async def fulltext_search(session: AsyncSession, query: str, k: int) -> list[Hit]:
    rows = await session.execute(_SQL, {"query": query, "k": k})
    return [Hit(chunk_id, score) for chunk_id, score in rows]
