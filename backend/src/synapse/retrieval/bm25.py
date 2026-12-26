"""R1: BM25 over Sudachi terms, computed in SQL.

For a query term t and a chunk c:

    idf(t)      = ln(1 + (N - df + 0.5) / (df + 0.5))          rare terms count more
    weight(t,c) = tf * (k1 + 1) / (tf + k1 * (1 - b + b * len(c) / avg_len))
                                                               repetition counts less and less,
                                                               and long chunks are damped
    score(c)    = sum over t of idf(t) * weight(t, c)

Row-level security applies to N, df and the average length as well. A user's scores depend
only on chunks they may read, so document frequencies reveal nothing about hidden documents.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.retrieval.types import Hit
from synapse.text.terms import search_terms

_SQL = text("""
WITH corpus AS MATERIALIZED (
  SELECT count(*)::float8 AS n, avg(token_count)::float8 AS avgdl FROM document_chunks
), hits AS (
  SELECT p.chunk_id, p.tf, count(*) OVER (PARTITION BY p.term) AS df
  FROM term_postings p WHERE p.term = ANY(:terms)
)
SELECT c.id,
       sum(ln(1 + (n - h.df + 0.5) / (h.df + 0.5))
           * h.tf * (CAST(:k1 AS float8) + 1)
           / (h.tf + CAST(:k1 AS float8)
              * (1 - CAST(:b AS float8) + CAST(:b AS float8) * c.token_count / avgdl))
       )::float8 AS score
FROM hits h JOIN document_chunks c ON c.id = h.chunk_id CROSS JOIN corpus
GROUP BY c.id ORDER BY score DESC, c.id LIMIT :k
""")


async def bm25_search(
    session: AsyncSession, query: str, k: int, *, k1: float = 1.2, b: float = 0.75
) -> list[Hit]:
    terms = sorted(set(search_terms(query)))
    if not terms:  # only particles, or nothing at all
        return []
    rows = await session.execute(_SQL, {"terms": terms, "k": k, "k1": k1, "b": b})
    return [Hit(chunk_id, score) for chunk_id, score in rows]
