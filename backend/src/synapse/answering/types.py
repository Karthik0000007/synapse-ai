"""Evidence, claims and answers."""

from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

from synapse.domain.decisions import Provenance

ClaimKind = Literal["documented", "inferred"]
# answered: checked claims. abstained: the evidence does not answer the question.
# search_only: no model answered (none configured, an outage, or the data rule), so the
# passages are shown as they are.
Outcome = Literal["answered", "abstained", "search_only"]


@dataclass(frozen=True, slots=True)
class Evidence:
    """One numbered item given to the model. The id is only valid within one question."""

    evidence_id: str
    provenance: Provenance  # inferred: the statement was a model's conclusion, not the document's
    text: str  # the statement, or the passage itself
    document_id: UUID
    document_title: str
    source_url: str
    before: str
    quote: str
    after: str
    decision_id: UUID | None = None
    decision_title: str | None = None
    decision_status: str | None = None
    statement_kind: str | None = None
    replaced_by: tuple[UUID, ...] = ()  # the newest approved replacement that the user may read


@dataclass(frozen=True, slots=True)
class Claim:
    text: str
    kind: ClaimKind
    evidence_ids: list[str]


@dataclass(frozen=True, slots=True)
class Answer:
    claims: list[Claim] = field(default_factory=list)
    abstained: bool = False
    missing: str | None = None
    superseded_notice: list[UUID] = field(default_factory=list)
