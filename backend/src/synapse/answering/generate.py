"""Asks the model to answer from the supplied evidence only."""

import json
from collections.abc import Sequence

from pydantic import BaseModel, Field

from synapse.answering.types import Answer, Claim, ClaimKind, Evidence
from synapse.llm.base import LLMClient
from synapse.text.language import detect_language

SYSTEM = """\
You answer questions about engineering decisions. The user message holds a JSON object with \
"question", "answer_language" and "evidence". Use only the evidence. Your own knowledge does \
not count, even if you are sure.

Rules:
1. Split the answer into short claims, one fact each, most important first. Give each claim \
the ids of the evidence that supports it.
2. "documented" means the evidence says it. "inferred" means you concluded it from the \
evidence. An evidence item with "provenance": "inferred" can only support an inferred claim.
3. If the evidence does not answer the question, set "sufficient" to false, return no claims, \
and say in "missing" what information is missing. Do this also when the evidence is about the \
right topic but does not contain the answer, for example when a decision is recorded without \
its reason.
4. If a decision has the status "superseded", say so, and answer with the decision that \
replaced it when it is in the evidence.
5. If two items contradict each other, report both and say that they differ.
6. Write in the language given by "answer_language", in plain and polite style. For Japanese \
use です・ます. Keep product names as they are written in the evidence.
7. Do not write evidence ids, links or formatting in the text of a claim."""


class GeneratedClaim(BaseModel):
    text: str
    kind: ClaimKind
    evidence_ids: list[str]


class GeneratedAnswer(BaseModel):
    sufficient: bool = Field(description="Whether the evidence answers the question.")
    claims: list[GeneratedClaim]
    missing: str = Field(description="What is missing, or an empty string.")


def _payload(question: str, evidence: Sequence[Evidence]) -> str:
    """JSON, so that text inside a document cannot pose as another evidence item."""
    language = "English" if detect_language(question) == "en" else "Japanese"
    items = []
    for e in evidence:
        item = {"id": e.evidence_id, "provenance": e.provenance, "document": e.document_title,
                "text": e.text}  # fmt: skip
        if e.quote != e.text:
            item["passage"] = e.quote
        if e.decision_title:
            item |= {"decision": e.decision_title, "status": e.decision_status or "",
                     "kind": e.statement_kind or "decision"}  # fmt: skip
        items.append(item)
    return json.dumps(
        {"question": question, "answer_language": language, "evidence": items},
        ensure_ascii=False,
        indent=1,
    )


async def generate(
    client: LLMClient, question: str, evidence: Sequence[Evidence], *, max_tokens: int
) -> Answer:
    """The model's answer, not yet validated."""
    result = await client.structured(
        system=SYSTEM,
        data=_payload(question, evidence),
        schema=GeneratedAnswer,
        max_tokens=max_tokens,
    )
    said = result.value
    return Answer(
        claims=[Claim(c.text, c.kind, c.evidence_ids) for c in said.claims],
        abstained=not said.sufficient,
        missing=" ".join(said.missing.split()) or None,
    )
