"""The scripted model for demos and browser tests has to serve extraction and answering."""

import json
from pathlib import Path

from synapse.answering.generate import GeneratedAnswer
from synapse.llm.facts import facts_script

FACTS = Path(__file__).parents[3] / "data" / "synthetic" / "FACTS.yaml"


def ask(evidence: list[dict[str, str]]) -> GeneratedAnswer:
    data = json.dumps({"question": "なぜですか", "evidence": evidence}, ensure_ascii=False)
    return GeneratedAnswer.model_validate(facts_script(FACTS)("", data, GeneratedAnswer))


def test_it_repeats_the_first_decision_and_cites_it() -> None:
    answer = ask(
        [
            {"id": "E1", "provenance": "explicit", "text": "Goで実装する", "decision": "追跡API"},
            {"id": "E2", "provenance": "inferred", "text": "軽いため", "decision": "追跡API"},
            {"id": "E3", "provenance": "explicit", "text": "別の話", "decision": "地図"},
            {"id": "E4", "provenance": "explicit", "text": "本文"},
        ]
    )
    assert answer.sufficient
    assert [(c.text, c.kind, c.evidence_ids) for c in answer.claims] == [
        ("Goで実装する", "documented", ["E1"]),
        ("軽いため", "inferred", ["E2"]),
    ]


def test_it_abstains_without_a_decision() -> None:
    answer = ask([{"id": "E1", "provenance": "explicit", "text": "本文"}])
    assert not answer.sufficient
    assert answer.claims == []
    assert answer.missing
