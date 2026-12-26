"""Checks every citation of a generated answer against the evidence that was supplied.

What this proves: each citation exists and was given to the model for this question.
What it does not prove: that the passage supports the claim. That is judged by a person
(docs/evaluation-methodology.md).
"""

import re
from collections.abc import Mapping
from uuid import UUID

from synapse.answering.types import Answer, Claim, ClaimKind, Evidence

_INLINE_ID = re.compile(r"\s*[\[(（【]\s*E\d+(?:\s*[,、]\s*E\d+)*\s*[\])）】]")


def validate(answer: Answer, supplied: Mapping[str, Evidence]) -> Answer:
    """Rules, in order:

    1. An evidence id that was not supplied is removed.
    2. A claim without any valid evidence is removed. This includes inferred claims: an
       inference has to rest on something the reader can check.
    3. A documented claim that rests only on inferred statements becomes inferred.
    4. With no claims left, the answer is an abstention.
    5. If a cited decision has been superseded, the answer names its replacement.
    """
    claims: list[Claim] = []
    notice: dict[UUID, None] = {}  # an ordered set
    for claim in answer.claims:
        ids = [i for i in dict.fromkeys(claim.evidence_ids) if i in supplied]
        text = " ".join(_INLINE_ID.sub("", claim.text).split())
        if not ids or not text:
            continue
        kind: ClaimKind = claim.kind
        if all(supplied[i].provenance == "inferred" for i in ids):
            kind = "inferred"
        claims.append(Claim(text, kind, ids))
        for i in ids:
            if supplied[i].decision_status == "superseded":
                notice.update(dict.fromkeys(supplied[i].replaced_by))

    if answer.abstained or not claims:
        return Answer(abstained=True, missing=answer.missing)
    return Answer(claims, False, answer.missing, list(notice))
