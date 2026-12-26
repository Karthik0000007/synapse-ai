"""Vocabulary and rules for decisions, shared by extraction, review, search and answers."""

from collections.abc import Iterable
from typing import Literal

StatementKind = Literal[
    "context", "problem", "alternative", "rationale", "constraint", "consequence"
]
Provenance = Literal["explicit", "inferred"]
DecisionStatus = Literal["proposed", "accepted", "superseded", "deprecated"]
RationaleStatus = Literal["explicit", "inferred", "unavailable"]
ReviewStatus = Literal["pending", "approved", "rejected"]
EntityType = Literal["service", "technology", "problem", "alternative", "incident"]
RelationshipType = Literal["AFFECTS", "ADDRESSES", "REJECTS", "SUPERSEDES", "RELATED_TO"]

# How a decision relates to each kind of thing. Code decides this, not the model.
RELATIONSHIP_FOR: dict[EntityType, RelationshipType] = {
    "service": "AFFECTS",
    "technology": "RELATED_TO",
    "problem": "ADDRESSES",
    "incident": "ADDRESSES",
    "alternative": "REJECTS",
}


def rationale_status(statements: Iterable[tuple[str, str]]) -> RationaleStatus:
    """From (kind, provenance) pairs. Computed here so that no model can claim it."""
    provenances = {provenance for kind, provenance in statements if kind == "rationale"}
    if "explicit" in provenances:
        return "explicit"
    return "inferred" if "inferred" in provenances else "unavailable"
