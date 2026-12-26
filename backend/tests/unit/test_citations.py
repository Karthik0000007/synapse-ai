"""The citation validator: one test per rule."""

from typing import Any
from uuid import UUID

from synapse.answering.citations import validate
from synapse.answering.types import Answer, Claim, Evidence

OLD, NEW = UUID(int=1), UUID(int=2)


def evidence(evidence_id: str, provenance: Any = "explicit", **extra: Any) -> Evidence:
    return Evidence(evidence_id, provenance, "t", UUID(int=9), "Doc", "https://x.test", "",
                    "quote", "", **extra)  # fmt: skip


SUPPLIED = {
    "E1": evidence("E1"),
    "E2": evidence("E2", "inferred"),
    "E3": evidence("E3", decision_id=OLD, decision_status="superseded", replaced_by=(NEW,)),
}


def check(*claims: Claim, **fields: Any) -> Answer:
    return validate(Answer(list(claims), **fields), SUPPLIED)


def test_unknown_id_is_removed() -> None:
    out = check(Claim("PostgreSQLを採用しました。", "documented", ["E1", "E99", "E1"]))
    assert out.claims == [Claim("PostgreSQLを採用しました。", "documented", ["E1"])]


def test_claim_without_valid_evidence_is_removed() -> None:
    out = check(Claim("ok", "documented", ["E1"]), Claim("invented", "documented", ["E99"]),
                Claim("guess", "inferred", []))  # fmt: skip
    assert [c.text for c in out.claims] == ["ok"]


def test_documented_claim_on_inferred_statements_is_relabelled() -> None:
    out = check(Claim("a", "documented", ["E2"]), Claim("b", "documented", ["E1", "E2"]))
    assert [c.kind for c in out.claims] == ["inferred", "documented"]


def test_an_inferred_claim_is_never_upgraded() -> None:
    assert check(Claim("a", "inferred", ["E1"])).claims[0].kind == "inferred"


def test_no_claims_left_is_an_abstention() -> None:
    out = check(Claim("invented", "documented", ["E99"]), missing="理由の記録がありません。")
    assert out == Answer(abstained=True, missing="理由の記録がありません。")


def test_an_abstention_carries_no_claims() -> None:
    out = check(Claim("but still", "documented", ["E1"]), abstained=True)
    assert out.abstained
    assert out.claims == []


def test_superseded_decision_names_its_replacement() -> None:
    assert check(Claim("a", "documented", ["E3"])).superseded_notice == [NEW]
    assert check(Claim("a", "documented", ["E1"])).superseded_notice == []


def test_ids_written_into_the_text_are_removed() -> None:
    out = check(Claim("採用しました [E1]。理由は速度です（E1、E99）。", "documented", ["E1"]))
    assert out.claims[0].text == "採用しました。理由は速度です。"
