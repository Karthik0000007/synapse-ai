"""Metrics of the benchmark. Pure functions, checked by hand in unit/test_metrics.py."""

import math
import random
from collections.abc import Sequence

from synapse.domain.spans import Span

Place = tuple[str, Span]  # (document, position)

FOUND = 0.5  # a passage counts as found when a result covers at least half of it


def overlap(wanted: Place, result: Place) -> float:
    """The part of `wanted` that `result` covers, from 0 to 1."""
    if wanted[0] != result[0]:
        return 0.0
    a, b = wanted[1], result[1]
    return max(0, min(a.end, b.end) - max(a.start, b.start)) / (a.end - a.start)


def recall(wanted: Sequence[Place], results: Sequence[Place]) -> float:
    """Labelled passages found, divided by labelled passages."""
    return sum(any(overlap(w, r) >= FOUND for r in results) for w in wanted) / len(wanted)


def reciprocal_rank(wanted: Sequence[Place], results: Sequence[Place]) -> float:
    for rank, r in enumerate(results, 1):
        if any(overlap(w, r) >= FOUND for w in wanted):
            return 1 / rank
    return 0.0


def wilson(hits: int, n: int, z: float = 1.959964) -> tuple[float, float]:
    """95% interval of a proportion."""
    if n == 0:
        return 0.0, 1.0
    p = hits / n
    middle = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, middle - half), min(1.0, middle + half)


def bootstrap_mean(values: Sequence[float], rounds: int = 2000) -> tuple[float, float]:
    """95% interval of a mean, by resampling the questions. The same input gives the same
    interval. With few questions, or when all values are equal, it is too narrow."""
    rng = random.Random(0)  # noqa: S311 (statistics, not security)
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(rounds))
    return means[int(0.025 * rounds)], means[int(0.975 * rounds) - 1]


def percentile(values: Sequence[float], p: int) -> float:
    """Nearest rank."""
    if not values:
        raise ValueError("no values")
    return sorted(values)[math.ceil(p / 100 * len(values)) - 1]
