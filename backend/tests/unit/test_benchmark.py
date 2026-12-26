"""The benchmark questions are well formed, and every passage exists in its document."""

import os
from collections import Counter
from pathlib import Path

import pytest

from evaluation.runner import check_split
from evaluation.schema import CATEGORIES, load_questions

# PLAN: dev and test, per category
SIZES = {"discovery": (8, 17), "rationale": (8, 17), "alternatives": (7, 13),
         "relationships": (5, 10), "unanswerable": (5, 10), "cross_language": (7, 13)}  # fmt: skip


def test_importing_the_runner_does_not_switch_databases() -> None:
    assert os.environ["SYNAPSE_DB_NAME"].startswith("synapse_test")


def test_the_split_has_the_planned_sizes() -> None:
    dev, test = load_questions("dev"), load_questions("test")
    for i, questions in enumerate((dev, test)):
        assert Counter(q.category for q in questions) == {c: SIZES[c][i] for c in CATEGORIES}
    ids = [q.id for q in dev + test]
    assert len(set(ids)) == 120
    assert len({q.question for q in dev + test}) == 120


@pytest.mark.parametrize("split", ["dev", "test"])
def test_passages_exist_exactly_once_in_their_documents(split: str) -> None:
    for q in load_questions(split):  # raises when a quotation cannot be located
        assert q.should_abstain == (q.category == "unanswerable")
        assert bool(q.passages) != q.should_abstain, q.id
        assert q.facts or q.should_abstain, q.id


def test_cross_language_questions_cross_languages() -> None:
    from synapse.text.language import detect_language

    for q in load_questions("dev") + load_questions("test"):
        assert detect_language(q.question) in (q.language, "mixed"), q.id
        if q.category == "cross_language":
            assert any(detect_language(p.quote) != q.language for p in q.passages), q.id


def test_the_test_split_needs_a_deliberate_confirmation(tmp_path: Path) -> None:
    log = tmp_path / "runs.log"
    check_split("dev", confirm="", log=log, run_id="x")
    assert not log.exists()
    with pytest.raises(SystemExit, match="CONFIRM=final"):
        check_split("test", confirm="", log=log, run_id="x")
    check_split("test", confirm="final", log=log, run_id="2026-R1")
    assert "2026-R1" in log.read_text(encoding="utf-8")
