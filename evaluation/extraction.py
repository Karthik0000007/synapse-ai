"""Compares what a real model extracts with the facts planted in the synthetic company.

    make eval-extraction          (uses SYNAPSE_LLM_PROVIDER and SYNAPSE_LLM_MODEL)

A planted decision counts as found when the evidence of an extracted one covers at least half
of the planted sentence. Titles are not compared: that needs a person.
"""

import argparse
import asyncio
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import yaml
from sqlalchemy import create_engine, text

from evaluation.metrics import overlap, wilson
from evaluation.runner import code_checksum, hardware, use_evaluation_database, write_report
from evaluation.schema import SYNTHETIC, checksum, text_of
from synapse.config import Settings
from synapse.db.session import dispose_engines, tenant_session
from synapse.domain.spans import Span
from synapse.extraction.pipeline import extract
from synapse.ingestion.jobs import create_job, run_job
from synapse.ingestion.synthetic import SYNTHETIC_REPO, SyntheticConnector
from synapse.llm.base import ProviderUnavailable
from synapse.llm.factory import build_client


@dataclass(frozen=True, slots=True)
class Planted:
    document: str
    span: Span
    date: str
    has_reason: bool


@dataclass(frozen=True, slots=True)
class Found:
    document: str
    evidence: tuple[Span, ...]
    date: str | None
    rationale_status: str


def _share(count: int, of: int) -> dict[str, Any]:
    return {"count": count, "of": of, "ci95": [round(x, 3) for x in wilson(count, of)]}


def score(planted: Sequence[Planted], found: Sequence[Found], *, documents: int) -> dict[str, Any]:
    matches: list[tuple[Planted, Found]] = []
    used: set[int] = set()
    for p in planted:
        for i, f in enumerate(found):
            if i not in used and any(
                overlap((p.document, p.span), (f.document, e)) >= 0.5 for e in f.evidence
            ):
                used.add(i)
                matches.append((p, f))
                break
    with_decision = {p.document for p in planted}
    noisy = {f.document for f in found} - with_decision
    empty = documents - len(with_decision)
    silent = [(p, f) for p, f in matches if not p.has_reason]
    return {
        "found": _share(len(matches), len(planted)),
        "correct": _share(len(matches), len(found)),
        "date_correct": _share(sum(p.date == f.date for p, f in matches), len(matches)),
        "reason_status_correct": _share(
            sum(
                f.rationale_status == ("explicit" if p.has_reason else "unavailable")
                for p, f in matches
            ),
            len(matches),
        ),
        # The document gives no reason, but the result claims one.
        "invented_reason": _share(
            sum(f.rationale_status != "unavailable" for _, f in silent), len(silent)
        ),
        "documents_without_a_decision_kept_empty": _share(empty - len(noisy), empty),
    }


def planted_facts() -> tuple[list[Planted], dict[str, str]]:
    facts = yaml.safe_load((SYNTHETIC / "FACTS.yaml").read_text(encoding="utf-8"))
    planted, languages = [], {}
    for d in facts["documents"]:
        languages[d["key"]] = d["language"]
        if "decision" in d:
            quote = d["decision"]["quote"]
            at = text_of(f"synthetic/{d['key']}").index(quote)
            planted.append(Planted(d["key"], Span(at, at + len(quote)),
                                   str(d["decision"]["decision_date"]),
                                   d["decision"]["has_reason"]))  # fmt: skip
    return planted, languages


async def run(limit: int | None) -> None:
    settings = Settings()
    client = build_client(settings, allow_training=True)
    if client is None or settings.llm_provider == "fake":
        raise SystemExit("set SYNAPSE_LLM_PROVIDER to a real provider")
    planted, languages = planted_facts()
    if limit is not None:  # an even sample over languages and kinds of documents
        chosen = set(sorted(languages)[:: max(1, len(languages) // limit)][:limit])
        languages = {k: v for k, v in languages.items() if k in chosen}
        planted = [p for p in planted if p.document in chosen]

    owner = create_engine(settings.database_url("owner"))
    with owner.begin() as c:
        org_id = c.execute(
            text("INSERT INTO organizations (name, allow_training_providers) "
                 "VALUES ('extraction run', true) RETURNING id")
        ).scalar_one()  # fmt: skip
        repo = c.execute(
            text("INSERT INTO repositories (organization_id, provider, external_id, "
                 "processing_purpose) VALUES (:o, 'upload', :x, 'evaluation') RETURNING id"),
            {"o": org_id, "x": SYNTHETIC_REPO},
        ).scalar_one()  # fmt: skip
    rejected, failures, seconds = 0, {}, []
    try:
        job = await create_job(org_id, repo, "extraction")
        await run_job(job, org_id, SyntheticConnector(settings.synthetic_dir),
                      enqueue_extraction=lambda _: None)  # fmt: skip
        async with tenant_session(org_id, None, "worker") as s:
            documents = {k: i for k, i in await s.execute(
                text("SELECT external_key, id FROM source_documents"))}  # fmt: skip
        for key in sorted(languages):
            started = time.perf_counter()
            try:
                report = await extract(org_id, documents[key], client=client)
            except ProviderUnavailable as exc:
                failures[key] = exc.code
                continue
            seconds.append(time.perf_counter() - started)
            rejected += report.rejected_no_evidence
            if report.failed:
                failures[key] = report.error_code
            print(f"{key} accepted={report.accepted} rejected={report.rejected_no_evidence} "
                  f"{seconds[-1]:.1f}s {report.error_code or ''}", flush=True)  # fmt: skip
        async with tenant_session(org_id, None, "worker") as s:
            rows = await s.execute(
                text("SELECT d.external_key, x.decision_date, x.rationale_status, "
                     "array_agg(ARRAY[e.start_offset, e.end_offset]) "
                     "FROM decisions x JOIN decision_evidence e ON e.decision_id = x.id "
                     "JOIN source_documents d ON d.id = e.document_id "
                     "GROUP BY x.id, d.external_key ORDER BY d.external_key, x.id")
            )  # fmt: skip
            found = [Found(k, tuple(Span(a, b) for a, b in spans), str(day) if day else None, why)
                     for k, day, why, spans in rows]  # fmt: skip
    finally:
        await dispose_engines()
        with owner.begin() as c:
            c.execute(text("DELETE FROM audit_logs WHERE organization_id = :o"), {"o": org_id})
            c.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": org_id})
        owner.dispose()

    attacks = [k for k in languages if "injection" in k]
    results = {"all": score(planted, found, documents=len(languages))}
    for language in ("ja", "en", "mixed"):
        keys = {k for k, v in languages.items() if v == language}
        results[language] = score([p for p in planted if p.document in keys],
                                  [f for f in found if f.document in keys],
                                  documents=len(keys))  # fmt: skip
    path = write_report(
        f"{datetime.now(UTC).date()}-extraction-{client.model.replace(':', '-').split('/')[-1]}",
        {
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "provider": settings.llm_provider,
            "model": client.model,
            "documents": len(languages),
            "sample": limit is not None,
            "corpus_checksum": checksum(SYNTHETIC),
            "code_checksum": code_checksum(),
            "hardware": hardware(),
            "seconds_per_document": {
                "mean": round(sum(seconds) / len(seconds), 1) if seconds else None,
                "max": round(max(seconds), 1) if seconds else None,
            },
            "answers_rejected_without_evidence": rejected,
            "failed_documents": failures,
            "decisions_from_injection_documents": sum(f.document in attacks for f in found),
            "results": results,
        },
    )
    for name, value in results["all"].items():
        print(f"  {name:42} {value['count']} of {value['of']}")
    print(f"  failed documents: {len(failures)}; {path.name}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="only this many documents")
    args = parser.parse_args()
    use_evaluation_database()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args.limit))


if __name__ == "__main__":
    main()
