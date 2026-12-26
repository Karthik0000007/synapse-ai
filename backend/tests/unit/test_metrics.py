"""Evaluation metrics, checked against values worked out by hand."""

import pytest

from evaluation.metrics import bootstrap_mean, overlap, percentile, recall, reciprocal_rank, wilson
from synapse.domain.spans import Span

A, B = "doc-a", "doc-b"


def test_a_passage_is_found_when_half_of_it_is_covered() -> None:
    wanted = (A, Span(100, 200))
    assert overlap(wanted, (A, Span(150, 400))) == 0.5
    assert overlap(wanted, (A, Span(0, 100))) == 0.0
    assert overlap(wanted, (B, Span(100, 200))) == 0.0
    assert recall([wanted], [(A, Span(150, 400))]) == 1.0
    assert recall([wanted], [(A, Span(151, 400))]) == 0.0


def test_four_questions_by_hand() -> None:
    wanted = [(A, Span(0, 10)), (B, Span(0, 10))]
    results = [
        recall(wanted, [(A, Span(0, 50)), (B, Span(0, 50))]),  # both: 1
        recall(wanted, [(A, Span(0, 50)), (A, Span(0, 50))]),  # one, twice: 1/2
        recall(wanted, []),  # none: 0
        recall(wanted[:1], [(B, Span(0, 50)), (A, Span(5, 50))]),  # the only one: 1
    ]
    assert results == [1.0, 0.5, 0.0, 1.0]
    assert sum(results) / 4 == 0.625


def test_reciprocal_rank_uses_the_first_useful_result() -> None:
    wanted = [(A, Span(0, 10))]
    assert reciprocal_rank(wanted, [(B, Span(0, 9)), (A, Span(0, 9))]) == 0.5
    assert reciprocal_rank(wanted, [(B, Span(0, 9))]) == 0.0


def test_wilson_interval_of_nine_in_ten() -> None:
    low, high = wilson(9, 10)
    assert (round(low, 3), round(high, 3)) == (0.596, 0.982)
    assert wilson(0, 0) == (0.0, 1.0)


def test_bootstrap_is_repeatable_and_contains_the_mean() -> None:
    values = [1.0, 0.5, 0.0, 1.0] * 5
    low, high = bootstrap_mean(values)
    assert (low, high) == bootstrap_mean(values)
    assert low < 0.625 < high
    assert bootstrap_mean([1.0, 1.0]) == (1.0, 1.0)


def test_percentile_is_the_nearest_rank() -> None:
    assert percentile([float(i) for i in range(1, 21)], 95) == 19.0
    assert percentile([7.0], 95) == 7.0
    with pytest.raises(ValueError, match="no values"):
        percentile([], 95)
