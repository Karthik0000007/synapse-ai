"""Decision extraction with a scripted model."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from itertools import pairwise
from typing import Any
from uuid import UUID

import pytest
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.answering.context import build_evidence
from synapse.db.session import tenant_session
from synapse.domain.spans import Span
from synapse.extraction.batch import extract_repository
from synapse.extraction.pipeline import extract, segments
from synapse.extraction.references import matches
from synapse.ingestion.importer import import_item
from synapse.knowledge.decisions import get_decision
from synapse.llm.base import ProviderUnavailable
from synapse.llm.fake import FakeLLM
from synapse.retrieval.expansion import FoundDecision
from synapse.retrieval.pipeline import Retrieved
from tests.db_helpers import reset_database
from tests.integration.fakes import make_item

DOC = """# ADR-0002 監査ログの保存先

令和5年2月14日 決定
この決定はADR-0001を置き換える。
監査ログの保存先としてＰｏｓｔｇｒｅＳＱＬを採用する。
理由は、注文と同じトランザクションで記録できるためである。
"""


@dataclass(frozen=True)
class Org:
    id: UUID
    repo: UUID


@pytest.fixture
async def org(owner_engine: AsyncEngine) -> Org:
    await reset_database(owner_engine)
    async with owner_engine.begin() as conn:
        org_id = (
            await conn.execute(text("INSERT INTO organizations (name) VALUES ('O') RETURNING id"))
        ).scalar_one()
        repo = (
            await conn.execute(
                text(
                    "INSERT INTO repositories (organization_id, provider, external_id, "
                    "processing_purpose) VALUES (:o, 'upload', 'r', 'test') RETURNING id"
                ),
                {"o": org_id},
            )
        ).scalar_one()
    return Org(org_id, repo)


async def add(org: Org, content: str = DOC, key: str = "docs/0002-audit.md") -> UUID:
    async with tenant_session(org.id, None, "worker") as s:
        await import_item(s, org.repo, make_item(key, content), enqueue_extraction=lambda _d: None)
        return UUID(
            str(
                (
                    await s.execute(
                        text("SELECT id FROM source_documents WHERE external_key = :k"), {"k": key}
                    )
                ).scalar_one()
            )
        )


def decision(**changes: Any) -> dict[str, Any]:
    return {
        "title": "監査ログにPostgreSQLを採用",
        "chosen_option": "PostgreSQL",
        "status": "accepted",
        "confidence": 0.8,
        "quotes": ["監査ログの保存先としてPostgreSQLを採用する。"],
        "date_quote": "令和5年2月14日 決定",
        "statements": [
            {"kind": "rationale", "body": "同じトランザクションで記録できる",
             "provenance": "explicit",
             "quotes": ["注文と同じトランザクションで記録できるためである。"]}
        ],
        "entities": [{"type": "technology", "name": "PostgreSQL"},
                     {"type": "service", "name": "監査基盤"}],
        "replaces": [],
        "replaced_by": [],
        **changes,
    }  # fmt: skip


def model(*decisions: dict[str, Any]) -> FakeLLM:
    return FakeLLM(lambda _s, _d, _t: {"decisions": list(decisions)})


async def rows(org: Org, sql: str, **params: Any) -> list[Any]:
    async with tenant_session(org.id, None, "worker") as s:
        return list((await s.execute(text(sql), params)).all())


async def test_stores_a_decision_with_stored_text_as_evidence(org: Org) -> None:
    doc = await add(org)
    report = await extract(org.id, doc, client=model(decision()))
    assert (report.accepted, report.rejected_no_evidence, report.failed) == (1, 0, 0)

    [row] = await rows(
        org,
        "SELECT title, review_status, rationale_status, decision_date::text, extractor_version "
        "FROM decisions",
    )
    assert row[:4] == ("監査ログにPostgreSQLを採用", "pending", "explicit", "2023-02-14")
    assert row[4].startswith("fake@")
    evidence = await rows(
        org,
        "SELECT e.quote, substring(d.raw_content from e.start_offset + 1 "
        "for e.end_offset - e.start_offset) FROM decision_evidence e "
        "JOIN source_documents d ON d.id = e.document_id",
    )
    assert len(evidence) == 2
    assert all(quote == stored for quote, stored in evidence)
    assert any("ＰｏｓｔｇｒｅＳＱＬ" in quote for quote, _ in evidence)  # not the model's copy


@pytest.mark.parametrize(("said", "stored"), [(0.8, 0.8), (95, 0.95), (1.0, 1.0), (-3, 0.0)])
async def test_confidence_given_in_percent_is_understood(
    org: Org, said: float, stored: float
) -> None:
    await extract(org.id, await add(org), client=model(decision(confidence=said)))
    assert await rows(org, "SELECT round(confidence::numeric, 4)::float8 FROM decisions") == [
        (stored,)
    ]


async def test_entity_edges_say_whether_the_name_was_quoted(org: Org) -> None:
    await extract(org.id, await add(org), client=model(decision()))
    edges = await rows(
        org,
        "SELECT e.name, r.relationship_type, r.provenance, r.review_status FROM relationships r "
        "JOIN entities e ON e.id = r.target_node_id ORDER BY 1",
    )
    assert edges == [("PostgreSQL", "RELATED_TO", "explicit", "pending"),
                     ("監査基盤", "AFFECTS", "inferred", "pending")]  # fmt: skip


async def test_document_without_a_decision(org: Org) -> None:
    llm = model()
    doc = await add(org, "# 用語集\n\n荷物: 預かった配送対象。\n")
    assert (await extract(org.id, doc, client=llm)).accepted == 0
    assert (await extract(org.id, doc, client=llm)).skipped == "unchanged"
    assert len(llm.calls) == 1
    assert await rows(org, "SELECT 1 FROM decisions") == []


async def test_no_reason_is_unavailable(org: Org) -> None:
    await extract(org.id, await add(org), client=model(decision(statements=[])))
    assert await rows(org, "SELECT rationale_status FROM decisions") == [("unavailable",)]


async def test_only_an_inferred_reason_is_inferred(org: Org) -> None:
    guess = {"kind": "rationale", "body": "運用が容易", "provenance": "inferred", "quotes": []}
    await extract(org.id, await add(org), client=model(decision(statements=[guess])))
    assert await rows(org, "SELECT rationale_status FROM decisions") == [("inferred",)]


async def test_unproved_explicit_statement_is_discarded_not_downgraded(org: Org) -> None:
    invented = {"kind": "rationale", "body": "費用が安い", "provenance": "explicit",
                "quotes": ["費用が半分になるためである。"]}  # fmt: skip
    report = await extract(org.id, await add(org), client=model(decision(statements=[invented])))
    assert (report.accepted, report.rejected_no_evidence) == (1, 1)
    assert await rows(org, "SELECT 1 FROM decision_statements") == []
    assert await rows(org, "SELECT rationale_status FROM decisions") == [("unavailable",)]


async def test_decision_without_a_verified_quote_is_rejected(org: Org) -> None:
    report = await extract(
        org.id, await add(org), client=model(decision(quotes=["MySQLを採用することにした。"]))
    )
    assert (report.accepted, report.rejected_no_evidence) == (0, 1)
    assert await rows(org, "SELECT 1 FROM graph_nodes") == []


async def test_invented_date_is_not_stored(org: Org) -> None:
    client = model(decision(date_quote="2020年1月1日に決定"))
    await extract(org.id, await add(org), client=client)
    assert await rows(org, "SELECT decision_date FROM decisions") == [(None,)]


async def test_rerun_on_unchanged_input_creates_nothing(org: Org) -> None:
    doc, llm = await add(org), model(decision())
    await extract(org.id, doc, client=llm)
    before = await rows(org, "SELECT id FROM decisions")
    assert (await extract(org.id, doc, client=llm)).skipped == "unchanged"
    assert await rows(org, "SELECT id FROM decisions") == before
    assert len(llm.calls) == 1


async def test_two_workers_store_one_set(org: Org) -> None:
    doc = await add(org)
    reports = await asyncio.gather(
        *(extract(org.id, doc, client=model(decision())) for _ in range(2))
    )
    assert sorted(r.accepted for r in reports) == [0, 1]
    assert len(await rows(org, "SELECT 1 FROM decisions")) == 1


@pytest.mark.parametrize(("status", "kept"), [("approved", 1), ("rejected", 1)])
async def test_edit_keeps_reviewed_decisions_without_duplicates(
    org: Org, status: str, kept: int
) -> None:
    doc = await add(org)
    first = await extract(org.id, doc, client=model(decision()))
    async with tenant_session(org.id, None, "worker") as s:
        await s.execute(text("UPDATE decisions SET review_status = :s"), {"s": status})
    await add(org, "まえがき\n\n" + DOC)
    report = await extract(org.id, doc, client=model(decision()))
    assert (report.accepted, report.duplicates) == (0, 1)
    assert (
        await rows(org, "SELECT id, review_status FROM decisions")
        == [(first.decision_ids[0], status)] * kept
    )


async def test_edit_replaces_pending_decisions(org: Org) -> None:
    doc = await add(org)
    first = await extract(org.id, doc, client=model(decision()))
    await add(org, "まえがき\n\n" + DOC)
    second = await extract(org.id, doc, client=model(decision(title="新しい題名")))
    assert second.accepted == 1
    assert second.decision_ids != first.decision_ids
    assert await rows(org, "SELECT title FROM decisions") == [("新しい題名",)]


async def test_edit_during_the_model_call_discards_the_answer(org: Org) -> None:
    doc = await add(org)

    class SlowModel(FakeLLM):
        async def structured(self, **kwargs: Any) -> Any:
            await add(org, "全面的に書き直した。\n")
            return await super().structured(**kwargs)

    report = await extract(
        org.id, doc, client=SlowModel(lambda _s, _d, _t: {"decisions": [decision()]})
    )
    assert report.skipped == "document_changed"
    assert await rows(org, "SELECT 1 FROM decisions") == []


async def test_unusable_output_is_recorded_and_retried_later(org: Org) -> None:
    doc = await add(org)
    report = await extract(org.id, doc, client=FakeLLM(lambda _s, _d, _t: {"wrong": 1}))
    assert (report.failed, report.error_code) == (1, "invalid_output")
    runs = await rows(org, "SELECT state, error_code FROM extraction_runs")
    assert runs == [("failed", "invalid_output")]
    assert (await extract(org.id, doc, client=model(decision()))).accepted == 1


async def test_outage_is_left_to_the_queue(org: Org) -> None:
    class Down(FakeLLM):
        async def structured(self, **_: Any) -> Any:
            raise ProviderUnavailable("timeout")

    with pytest.raises(ProviderUnavailable):
        await extract(org.id, await add(org), client=Down())
    assert await rows(org, "SELECT 1 FROM extraction_runs") == []


OLD = "# ADR-0001 監査ログ\n\nMongoDBを監査ログに採用する。\nこの決定はADR-0002で置き換えた。\n"


def two_documents(says: str) -> Callable[[str, str, type[BaseModel]], dict[str, Any]]:
    def script(_s: str, data: str, _t: type[BaseModel]) -> dict[str, Any]:
        if "ADR-0002 監査ログ" in data:
            quote = {"reference": "ADR-0001", "quote": "この決定はADR-0001を置き換える。"}
            return {"decisions": [decision(replaces=[quote] if says == "new" else [])]}
        quote = {"reference": "ADR 2", "quote": "この決定はADR-0002で置き換えた。"}
        old = decision(quotes=["MongoDBを監査ログに採用する。"], statements=[], title="旧",
                       date_quote="", replaced_by=[quote] if says == "old" else [])  # fmt: skip
        return {"decisions": [old]}

    return script


@pytest.mark.parametrize("says", ["new", "old"])
async def test_reference_becomes_a_pending_edge_from_new_to_old(org: Org, says: str) -> None:
    """Either document may say it, and the older one is extracted first."""
    await add(org, OLD, "docs/0001-audit.md")
    await add(org)
    report = await extract_repository(org.id, org.repo, client=FakeLLM(two_documents(says)))
    assert report.accepted == 2
    edges = await rows(
        org,
        "SELECT n.title, o.title, r.review_status, r.provenance FROM relationships r "
        "JOIN decisions n ON n.id = r.source_node_id JOIN decisions o ON o.id = r.target_node_id "
        "WHERE r.relationship_type = 'SUPERSEDES'",
    )
    assert edges == [("監査ログにPostgreSQLを採用", "旧", "pending", "explicit")]


async def test_unknown_reference_stays_unresolved(org: Org) -> None:
    quote = {"reference": "ADR-0001", "quote": "この決定はADR-0001を置き換える。"}
    await extract(org.id, await add(org), client=model(decision(replaces=[quote])))
    assert await rows(org, "SELECT reference FROM decision_references") == [("ADR-0001",)]
    assert await rows(org, "SELECT 1 FROM relationships WHERE relationship_type='SUPERSEDES'") == []


REPLACES = {"reference": "ADR-0001", "quote": "この決定はADR-0001を置き換える。"}


async def test_the_sentence_about_a_replacement_does_not_prove_the_decision(org: Org) -> None:
    """It stands first in most decision records, so it used to be quoted for the decision."""
    report = await extract(org.id, await add(org), client=model(decision(replaces=[REPLACES])))
    async with tenant_session(org.id, None, "worker") as s:
        detail = await get_decision(s, report.decision_ids[0])
        found = Retrieved([], [FoundDecision(report.decision_ids[0], "passage", None)])
        evidence = await build_evidence(s, found, max_tokens=5000)
    own = "監査ログの保存先としてＰｏｓｔｇｒｅＳＱＬを採用する。"
    assert [(p.quote, p.purpose) for p in detail.evidence] == [
        (own, "decision"),
        ("この決定はADR-0001を置き換える。", "reference"),
    ]
    assert evidence[0].quote == own


async def test_two_decisions_may_quote_the_same_replacement(org: Org) -> None:
    second = decision(
        title="記録方法", replaces=[REPLACES], date_quote="", statements=[],
        quotes=["理由は、注文と同じトランザクションで記録できるためである。"],
    )  # fmt: skip
    report = await extract(
        org.id, await add(org), client=model(decision(replaces=[REPLACES]), second)
    )
    assert report.accepted == 2


@pytest.mark.parametrize(
    ("reference", "key", "expected"),
    [
        ("ADR-0004", "adr/0004-audit.md", True),
        ("ADR014", "docs/adr014-use-fetch.md", True),
        ("ＡＤＲ－１４", "docs/adr014-use-fetch.md", True),
        ("ADR-4", "adr/0014-x.md", False),
        ("ADR-0040", "adr/0004-x.md", False),
        ("監査ログの保存先", "adr/0004-x.md", True),
        ("4年前の決定", "adr/0004-x.md", False),
    ],
)
def test_reference_matching(reference: str, key: str, expected: bool) -> None:
    assert matches(reference, key, "監査ログの保存先") is expected


@pytest.mark.parametrize("limit", [50, 200, 1000])
def test_segments_cover_the_document_and_fit(limit: int) -> None:
    from synapse.llm.base import estimate_tokens

    raw = "".join(
        f"# 見出し{i}\n\n{'本文です。' * (i * 7)}\n\ntext {'word ' * i}\n\n" for i in range(12)
    )
    parts = list(segments(raw, limit))
    assert parts[0].start == 0
    assert parts[-1].end == len(raw)
    assert all(a.end == b.start for a, b in pairwise(parts))
    assert all(estimate_tokens(raw[p.start : p.end]) <= limit for p in parts)


def test_short_document_is_one_segment() -> None:
    assert list(segments(DOC, 5000)) == [Span(0, len(DOC))]
    assert list(segments("  \n", 5000)) == []
