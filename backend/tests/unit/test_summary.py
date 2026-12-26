"""Tables in the documents are generated from the reports, so nobody types a number."""

import json
from pathlib import Path
from typing import Any

import pytest

from evaluation.summary import REPORTS, fill, interval, newest, paired_row, search_table


def report(stage: str, model: str | None, at: str, mean: float) -> dict[str, Any]:
    value = {"n": 35, "mean": mean, "ci95": [mean - 0.1, mean + 0.1]}
    cell = {"recall_at_5": value, "evidence_recall": value, "mrr_at_5": value}
    return {
        "at": at, "stage": stage, "split": "dev", "code_checksum": "abc",
        "questions": {"total": 40, "verified_by_a_person": 0},
        "embedding": {"model": model} if model else None,
        "results": {"all": cell, "language:ja": cell, "language:en": cell,
                    "category:cross_language": cell,
                    "latency_ms": {"p50": 14.42, "p95": 80.6, "n": 40}},
    }  # fmt: skip


def test_an_interval_is_always_shown_with_its_value() -> None:
    assert interval({"n": 35, "mean": 0.8214, "ci95": [0.7, 0.9286]}) == "0.82 (0.70–0.93)"


def test_the_newest_report_of_a_stage_and_model_counts(tmp_path: Path) -> None:
    for name, value in (
        ("2026-01-01-a-R1-dev", report("R1", None, "2026-01-01T00:00:00+00:00", 0.2)),
        ("2026-01-02-b-R1-dev", report("R1", None, "2026-01-02T00:00:00+00:00", 0.7)),
        ("2026-01-02-b-R2-m-dev", report("R2", "org/m", "2026-01-02T00:00:00+00:00", 0.5)),
    ):
        (tmp_path / f"{name}.json").write_text(json.dumps(value), encoding="utf-8")
    (tmp_path / "2026-01-02-load-R1.json").write_text("{}", encoding="utf-8")
    found = newest(tmp_path)
    assert [(k, r["results"]["all"]["recall_at_5"]["mean"]) for k, r in found.items()] == [
        (("R1", ""), 0.7),
        (("R2", "m"), 0.5),
    ]


def test_a_table_has_one_row_per_report() -> None:
    rows = search_table(
        {("R1", ""): report("R1", None, "2026-01-02T00:00:00+00:00", 0.7)}, "en"
    ).splitlines()
    assert len(rows) == 3
    assert "0.70 (0.60–0.80)" in rows[2]
    assert "14 / 81 ms" in rows[2]


def test_the_stored_reports_can_be_read() -> None:
    reports = newest(REPORTS)
    assert ("R1", "") in reports
    assert len(search_table(reports, "ja").splitlines()) == len(reports) + 2


def test_two_searches_are_compared_question_by_question() -> None:
    def rows(*values: float | None) -> dict[str, Any]:
        return {"rows": [{"id": str(i), "recall5": v} for i, v in enumerate(values)]}

    row = paired_row(rows(0.0, 1.0, 0.5, None), rows(1.0, 1.0, 0.0, None))
    assert row[0].startswith("+0.17 (")  # (1 + 0 - 0.5) / 3; the unanswerable one is left out
    assert row[1:] == ["1", "1", "no"]
    assert paired_row(rows(*[0.0] * 9), rows(*[1.0] * 9))[3] == "yes"
    with pytest.raises(ValueError, match="questions"):
        paired_row(rows(0.0), rows(0.0, 1.0))


def test_only_the_marked_part_of_a_document_changes() -> None:
    before = "a\n<!-- begin:x -->\nold\n<!-- end:x -->\nb\n"
    assert fill(before, {"x": "new"}) == "a\n<!-- begin:x -->\nnew\n<!-- end:x -->\nb\n"
    assert fill(fill(before, {"x": "new"}), {"x": "new"}) == fill(before, {"x": "new"})


def test_an_unknown_or_unclosed_marker_is_an_error() -> None:
    with pytest.raises(KeyError):
        fill("<!-- begin:y -->\n<!-- end:y -->", {"x": "new"})
    with pytest.raises(ValueError, match="y"):
        fill("<!-- begin:y -->\ntext", {"y": "new"})
