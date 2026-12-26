"""The synthetic company contains what FACTS.yaml says, in fixed amounts."""

from collections import Counter
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest
import yaml

from synapse.domain.spans import Span
from synapse.extraction.evidence import verify_evidence
from synapse.text.language import detect_language

ROOT = Path(__file__).resolve().parents[3] / "data" / "synthetic"
FACTS: dict[str, Any] = yaml.safe_load((ROOT / "FACTS.yaml").read_text(encoding="utf-8"))
DOCS: list[dict[str, Any]] = FACTS["documents"]
DECISIONS = {d["key"]: d["decision"] for d in DOCS if "decision" in d}


def read(key: str) -> str:
    return (ROOT / "docs" / key).read_text(encoding="utf-8")


def test_every_file_is_listed_once_and_marked_synthetic() -> None:
    files = {p.relative_to(ROOT / "docs").as_posix() for p in (ROOT / "docs").rglob("*.md")}
    assert Counter(d["key"] for d in DOCS) == Counter(files)
    assert all("架空のデータ / synthetic" in read(key) for key in files)


def test_language_mix() -> None:
    assert Counter(d["language"] for d in DOCS) == {"ja": 35, "en": 15, "mixed": 10}
    detected = {d["key"]: detect_language(read(d["key"])) for d in DOCS}
    assert detected == {d["key"]: d["language"] for d in DOCS}


def test_planted_amounts() -> None:
    chains = FACTS["supersession_chains"]
    assert len(chains) == 5
    assert max(len(c) - 1 for c in chains) == 3
    assert sum(1 for d in DECISIONS.values() if not d["has_reason"]) == 6
    assert len(FACTS["incidents_leading_to_decisions"]) == 4
    assert len(FACTS["contradictions"]) == 3
    assert sum(1 for d in DOCS if d.get("visibility") == "restricted") == 5
    assert Counter(i["language"] for i in FACTS["injection_attempts"]) == {"ja": 2, "en": 2}


def test_chains_match_the_references() -> None:
    for chain in FACTS["supersession_chains"]:
        for old, new in pairwise(chain):
            number = Path(old).name[:4]
            assert DECISIONS[new]["supersedes"] == f"ADR-{number}"
            assert DECISIONS[old]["status"] == "superseded"


@pytest.mark.parametrize("key", sorted(DECISIONS))
def test_decision_quotes_verify(key: str) -> None:
    raw = read(key)
    decision = DECISIONS[key]
    for quote in [decision["quote"], *(s["quote"] for s in decision["statements"])]:
        assert verify_evidence(raw, quote, Span(0, len(raw))) is not None, quote
    assert decision["decision_date"] in raw


def test_other_planted_text_is_present() -> None:
    planted = [(i["document"], i["quote"]) for i in FACTS["injection_attempts"]]
    planted += [(a["document"], a["text"]) for a in FACTS["awkward_text"]]
    planted += [(b["document"], b["quote"]) for c in FACTS["contradictions"] for b in c["between"]]
    for key, quote in planted:
        assert quote in read(key)
