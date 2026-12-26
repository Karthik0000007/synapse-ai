from uuid import UUID

import pytest

from synapse.retrieval.rrf import fuse_rrf

a, b, c = (UUID(int=i) for i in (1, 2, 3))


def test_rrf_order_and_score() -> None:
    out = fuse_rrf([[a, b, c], [c, a]])
    assert [x for x, _ in out] == [a, c, b]
    assert out[0][1] == pytest.approx(1 / 61 + 1 / 62)


def test_empty_and_single_rankings() -> None:
    assert fuse_rrf([]) == []
    assert fuse_rrf([[], []]) == []
    assert [x for x, _ in fuse_rrf([[c, a, b]])] == [c, a, b]


def test_ties_are_stable_and_repeats_earn_nothing() -> None:
    assert [x for x, _ in fuse_rrf([[b], [a]])] == [a, b]
    assert fuse_rrf([[a, a, b]]) == [(a, pytest.approx(1 / 61)), (b, pytest.approx(1 / 62))]
