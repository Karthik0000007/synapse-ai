"""Turns what a model said into what may be stored. Pure code: no model, no database.

A quote counts only if `verify_evidence` finds it in the part of the document the model was
given. An explicit statement without a verified quote is discarded, not downgraded, because
a model that invents a quote gives no reason to trust the statement either.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

from synapse.domain.decisions import (
    DecisionStatus,
    EntityType,
    Provenance,
    RationaleStatus,
    StatementKind,
    rationale_status,
)
from synapse.domain.spans import Span
from synapse.extraction.evidence import verify_evidence
from synapse.extraction.schemas import ExtractedDecision, ExtractedReference
from synapse.text.dates import parse_date
from synapse.text.offsets import normalize

MAX_LABEL_CHARS = 300  # titles, options and names
MAX_BODY_CHARS = 2000


@dataclass(frozen=True, slots=True)
class AcceptedStatement:
    kind: StatementKind
    body: str
    provenance: Provenance
    evidence: tuple[Span, ...]


@dataclass(frozen=True, slots=True)
class AcceptedEntity:
    type: EntityType
    name: str
    normalized_name: str
    provenance: Provenance  # explicit only if the name is in a verified quote


@dataclass(frozen=True, slots=True)
class AcceptedDecision:
    title: str
    chosen_option: str | None
    status: DecisionStatus
    confidence: float
    decision_date: date | None
    evidence: tuple[Span, ...]  # states the decision
    reference_evidence: tuple[Span, ...]  # only says which decision it replaces
    statements: tuple[AcceptedStatement, ...]
    entities: tuple[AcceptedEntity, ...]
    supersedes: tuple[str, ...]
    superseded_by: tuple[str, ...]

    @property
    def rationale_status(self) -> RationaleStatus:
        return rationale_status((s.kind, s.provenance) for s in self.statements)


@dataclass(slots=True)
class Acceptance:
    decisions: list[AcceptedDecision] = field(default_factory=list)
    rejected_no_evidence: int = 0  # decisions and explicit statements


def clean(text: str, limit: int) -> str:
    """One line without control characters (PostgreSQL rejects NUL), cut to `limit`."""
    visible = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in text)
    return " ".join(visible.split())[:limit]


def entity_key(name: str) -> str:
    return normalize(name).text.casefold().strip()


def _verified(raw: str, quotes: list[str], window: Span) -> tuple[Span, ...]:
    spans = {verify_evidence(raw, quote, window) for quote in quotes}
    return tuple(sorted((s for s in spans if s is not None), key=lambda s: (s.start, s.end)))


def _references(
    raw: str, items: list[ExtractedReference], window: Span
) -> tuple[list[str], list[Span]]:
    """References whose passage is real and contains the identifier itself."""
    names: list[str] = []
    spans: list[Span] = []
    for item in items:
        reference = clean(item.reference, MAX_LABEL_CHARS)
        span = verify_evidence(raw, item.quote, window)
        if not reference or span is None:
            continue
        passage = entity_key(raw[span.start : span.end])
        if entity_key(reference) in passage or _digits(reference) & _digits(passage):
            names.append(reference)
            spans.append(span)
    return names, spans


def _share(value: float) -> float:
    """Between 0 and 1. Some models answer in percent."""
    return min(1.0, max(0.0, value / 100 if value > 1 else value))


def _digits(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"\d{1,9}", unicodedata.normalize("NFKC", text))}


def accept(raw: str, window: Span, found: list[ExtractedDecision]) -> Acceptance:
    result = Acceptance()
    for item in found:
        own = _verified(raw, item.quotes, window)
        title = clean(item.title, MAX_LABEL_CHARS)
        if not own or not title:
            result.rejected_no_evidence += 1
            continue

        statements: list[AcceptedStatement] = []
        for s in item.statements:
            body = clean(s.body, MAX_BODY_CHARS)
            evidence = _verified(raw, s.quotes, window)
            if s.provenance == "explicit" and not evidence:
                result.rejected_no_evidence += 1
            elif body:
                statements.append(AcceptedStatement(s.kind, body, s.provenance, evidence))

        supersedes, said_new = _references(raw, item.replaces, window)
        superseded_by, said_old = _references(raw, item.replaced_by, window)
        references = tuple(sorted({*said_new, *said_old} - {*own}, key=lambda s: (s.start, s.end)))

        dated = verify_evidence(raw, item.date_quote, window)
        proofs = [*own, *references, *(e for st in statements for e in st.evidence)]
        quoted = [entity_key(raw[s.start : s.end]) for s in proofs]
        entities: dict[tuple[EntityType, str], AcceptedEntity] = {}
        for entity in item.entities:
            name, key = clean(entity.name, MAX_LABEL_CHARS), entity_key(entity.name)
            if key:
                seen: Provenance = "explicit" if any(key in q for q in quoted) else "inferred"
                entities[entity.type, key] = AcceptedEntity(entity.type, name, key, seen)

        result.decisions.append(
            AcceptedDecision(
                title=title,
                chosen_option=clean(item.chosen_option, MAX_LABEL_CHARS) or None,
                status=item.status,
                confidence=_share(item.confidence),
                decision_date=parse_date(raw[dated.start : dated.end]) if dated else None,
                evidence=own,
                reference_evidence=references,
                statements=tuple(statements),
                entities=tuple(entities.values()),
                supersedes=tuple(dict.fromkeys(supersedes)),
                superseded_by=tuple(dict.fromkeys(superseded_by)),
            )
        )
    return result
