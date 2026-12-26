"""Scoring of extracted decisions against planted facts, checked by hand."""

from evaluation.extraction import Found, Planted, score
from synapse.domain.spans import Span

PLANTED = [
    Planted("a.md", Span(10, 20), "2024-01-01", True),
    Planted("b.md", Span(10, 20), "2024-01-02", False),
    Planted("c.md", Span(10, 20), "2024-01-03", True),
]


def test_a_hand_calculated_example() -> None:
    found = [
        Found("a.md", (Span(0, 30),), "2024-01-01", "explicit"),  # right in every respect
        Found("b.md", (Span(12, 40),), None, "inferred"),  # found, but date and reason are wrong
        Found("b.md", (Span(50, 60),), None, "unavailable"),  # not a planted decision
        Found("injection.md", (Span(0, 9),), None, "unavailable"),  # there is none in this file
    ]
    result = score(PLANTED, found, documents=5)
    assert result["found"]["count"] == 2
    assert result["found"]["of"] == 3
    assert result["correct"] == {**result["correct"], "count": 2, "of": 4}
    assert result["date_correct"]["count"] == 1
    assert result["reason_status_correct"]["count"] == 1
    assert result["invented_reason"] == {**result["invented_reason"], "count": 1, "of": 1}
    assert result["documents_without_a_decision_kept_empty"]["count"] == 1
    assert result["documents_without_a_decision_kept_empty"]["of"] == 2


def test_two_answers_for_one_decision_count_once() -> None:
    twice = [Found("a.md", (Span(10, 20),), None, "explicit")] * 2
    result = score(PLANTED, twice, documents=3)
    assert result["found"]["count"] == 1
    assert result["correct"]["count"] == 1
