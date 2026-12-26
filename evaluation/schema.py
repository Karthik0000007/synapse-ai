"""The benchmark questions and the corpus they are asked about."""

import hashlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml

from synapse.domain.spans import Span
from synapse.extraction.evidence import verify_evidence

ROOT = Path(__file__).resolve().parent
SYNTHETIC = ROOT.parent / "data" / "synthetic"
BACKSTAGE = ROOT / "corpus" / "backstage"
CATEGORIES = ("discovery", "rationale", "alternatives", "relationships", "unanswerable",
              "cross_language")  # fmt: skip
Corpus = Literal["synthetic", "public"]


@dataclass(frozen=True, slots=True)
class Passage:
    document: str  # "synthetic/adr/0001-….md" or "backstage/docs/….md"
    quote: str
    span: Span


@dataclass(frozen=True, slots=True)
class Question:
    id: str
    category: str
    language: str
    asked_by: str  # role of the demo user who asks
    question: str
    facts: str
    passages: tuple[Passage, ...]
    verified_by: str | None  # a person's initials, or None for a draft

    @property
    def should_abstain(self) -> bool:
        return not self.passages

    @property
    def corpus(self) -> Corpus:
        public = "Backstage" in self.question or any(
            p.document.startswith("backstage/") for p in self.passages
        )
        return "public" if public else "synthetic"


def path_of(document: str) -> Path:
    source, _, key = document.partition("/")
    return (SYNTHETIC / "docs" if source == "synthetic" else BACKSTAGE) / key


@lru_cache(maxsize=256)
def text_of(document: str) -> str:
    return path_of(document).read_bytes().decode("utf-8-sig").replace("\r\n", "\n")


def _passage(question: str, raw: dict[str, str]) -> Passage:
    content = text_of(raw["document"])
    span = verify_evidence(content, raw["quote"], Span(0, len(content)))
    if span is None:
        raise ValueError(f"{question}: not found exactly once in {raw['document']}: {raw['quote']}")
    return Passage(raw["document"], raw["quote"], span)


def load_questions(split: str) -> list[Question]:
    rows: list[dict[str, Any]] = yaml.safe_load(
        (ROOT / "questions" / f"{split}.yaml").read_text(encoding="utf-8")
    )
    return [
        Question(
            id=r["id"],
            category=r["category"],
            language=r["language"],
            asked_by=r["asked_by"],
            question=r["question"],
            facts=r.get("facts", ""),
            passages=tuple(_passage(r["id"], p) for p in r.get("passages", [])),
            verified_by=r["verified_by"],
        )
        for r in rows
    ]


def checksum(*roots: Path, pattern: str = "**/*") -> str:
    """Of file names and contents. Line endings do not matter, so Windows and Linux agree."""
    digest = hashlib.sha256()
    for root in roots:
        for path in sorted(p for p in root.glob(pattern) if p.is_file()):
            if "__pycache__" in path.parts:
                continue
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:12]
