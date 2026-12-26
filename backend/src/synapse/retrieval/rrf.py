"""Reciprocal rank fusion.

BM25 scores and cosine similarities are on different scales, so adding them means nothing.
RRF ignores the scores and uses positions: an item at rank r in a list earns 1 / (k + r).
Items that several lists place high win. `k` damps the advantage of the very first places.
"""

from collections.abc import Sequence
from uuid import UUID


def fuse_rrf(rankings: Sequence[Sequence[UUID]], k: int = 60) -> list[tuple[UUID, float]]:
    scores: dict[UUID, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(dict.fromkeys(ranking), start=1):  # a repeat earns nothing
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    # Ties are broken by id, so the same input always gives the same order.
    return sorted(scores.items(), key=lambda pair: (-pair[1], pair[0]))
