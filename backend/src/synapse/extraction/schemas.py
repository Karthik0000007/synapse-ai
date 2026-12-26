"""What the model is asked to return.

Lists and empty strings stand for "nothing", because optional fields are not in the JSON
Schema subset that every provider supports. The descriptions are part of the prompt.
"""

from pydantic import BaseModel, Field

from synapse.domain.decisions import DecisionStatus, EntityType, Provenance, StatementKind


class ExtractedStatement(BaseModel):
    kind: StatementKind
    body: str = Field(description="One sentence, in the language of the document.")
    provenance: Provenance = Field(
        description="explicit if the document says it; inferred if you conclude it."
    )
    quotes: list[str] = Field(description="Passages copied exactly from the document.")


class ExtractedEntity(BaseModel):
    type: EntityType
    name: str = Field(description="The name as written in the document.")


class ExtractedReference(BaseModel):
    reference: str = Field(description="The other decision's identifier, such as ADR-0012.")
    quote: str = Field(description="The passage that says so, copied exactly.")


class ExtractedDecision(BaseModel):
    title: str = Field(description="Short title, in the language of the document.")
    chosen_option: str = Field(description="What was chosen, or an empty string.")
    status: DecisionStatus
    confidence: float = Field(description="From 0 to 1: how sure you are that you read it right.")
    quotes: list[str] = Field(description="Passages that state the decision, copied exactly.")
    date_quote: str = Field(description="The passage with the decision date, or an empty string.")
    statements: list[ExtractedStatement]
    entities: list[ExtractedEntity]
    replaces: list[ExtractedReference] = Field(description="Decisions that this one replaces.")
    replaced_by: list[ExtractedReference] = Field(description="Decisions that replace this one.")


class Extraction(BaseModel):
    decisions: list[ExtractedDecision]
