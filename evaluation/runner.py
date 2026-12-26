"""Runs one retrieval stage over the benchmark and writes a report.

    make eval STAGE=R1 SPLIT=dev
    make eval STAGE=R1 SPLIT=test CONFIRM=final     (each use is recorded)

It calls the same `retrieve` and `build_evidence` as the product, as the user who asks.
"""

import argparse
import asyncio
import json
import os
import platform
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, get_args

from evaluation.corpus import World, build, code_checksum
from evaluation.metrics import Place, bootstrap_mean, percentile, recall, reciprocal_rank, wilson
from evaluation.schema import CATEGORIES, ROOT, Question, load_questions, text_of
from synapse.answering.context import build_evidence
from synapse.config import Settings
from synapse.db.session import dispose_engines, tenant_session
from synapse.domain.spans import Span
from synapse.retrieval.pipeline import retrieve
from synapse.retrieval.types import Embedder, Reranker, RetrievalConfig, Stage

REPORTS = ROOT / "reports"
EVIDENCE_TOKENS = 20_000


@dataclass(slots=True)
class Row:
    id: str
    category: str
    language: str
    corpus: str
    should_abstain: bool
    recall5: float | None  # None for unanswerable questions
    recall_evidence: float | None  # in everything the model would be given
    rr: float | None
    bm25: float
    similarity: float
    ms: float


def use_evaluation_database() -> None:
    """Only when run as a program: a test that imports this module must not switch databases."""
    os.environ["SYNAPSE_DB_NAME"] = "synapse_eval"


def check_split(split: str, *, confirm: str, log: Path, run_id: str) -> None:
    if split == "dev":
        return
    if confirm != "final":
        raise SystemExit("the test split is for final results only: add CONFIRM=final")
    with log.open("a", encoding="utf-8") as f:
        f.write(f"{datetime.now(UTC).isoformat(timespec='seconds')} {run_id}\n")


async def measure(
    world: World,
    questions: Sequence[Question],
    stage: Stage,
    *,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    config: RetrievalConfig | None = None,
    evidence: bool = True,
) -> list[Row]:
    rows = []
    for q in questions:
        async with tenant_session(world.org_id, world.users[q.asked_by], "app") as s:
            started = time.perf_counter()
            found = await retrieve(s, q.question, stage, k=5, embedder=embedder,
                                   reranker=reranker, config=config)  # fmt: skip
            ms = (time.perf_counter() - started) * 1000
            supplied = (await build_evidence(s, found, max_tokens=EVIDENCE_TOKENS)
                        if evidence else [])  # fmt: skip
        wanted: list[Place] = [(p.document, p.span) for p in q.passages]
        top: list[Place] = [
            (world.documents[c.document_id], Span(c.start, c.end)) for c in found.chunks
        ]
        given: list[Place] = []
        for e in supplied:
            name = world.documents[e.document_id]
            at = text_of(name).find(e.quote)
            given.append((name, Span(at, at + len(e.quote))))
        rows.append(
            Row(q.id, q.category, q.language, q.corpus, q.should_abstain,
                recall(wanted, top) if wanted else None,
                recall(wanted, given) if wanted and evidence else None,
                reciprocal_rank(wanted, top) if wanted else None,
                round(found.best_bm25, 3), round(found.best_similarity, 4), round(ms, 1))
        )  # fmt: skip
    return rows


def _mean(values: list[float]) -> dict[str, Any]:
    low, high = bootstrap_mean(values)
    return {"n": len(values), "mean": round(sum(values) / len(values), 4),
            "ci95": [round(low, 4), round(high, 4)]}  # fmt: skip


def summarise(rows: Sequence[Row]) -> dict[str, Any]:
    groups: dict[str, Callable[[Row], bool]] = {
        "all": lambda r: True,
        "corpus:synthetic": lambda r: r.corpus == "synthetic",
        "corpus:public": lambda r: r.corpus == "public",
        "language:ja": lambda r: r.language == "ja" and r.category != "cross_language",
        "language:en": lambda r: r.language == "en" and r.category != "cross_language",
        **{f"category:{c}": (lambda r, c=c: r.category == c) for c in CATEGORIES},
    }
    out: dict[str, Any] = {}
    for name, belongs in groups.items():
        chosen = [r for r in rows if belongs(r) and not r.should_abstain]
        if not chosen:
            continue
        out[name] = {"recall_at_5": _mean([r.recall5 for r in chosen if r.recall5 is not None])}
        given = [r.recall_evidence for r in chosen if r.recall_evidence is not None]
        if given:
            out[name]["evidence_recall"] = _mean(given)
        out[name]["mrr_at_5"] = _mean([r.rr for r in chosen if r.rr is not None])
    silent = [r for r in rows if r.should_abstain]
    empty = sum(r.bm25 == 0 and r.similarity == 0 for r in silent)
    out["unanswerable_without_any_match"] = {
        "n": len(silent), "count": empty, "ci95": [round(x, 4) for x in wilson(empty, len(silent))]
    }  # fmt: skip
    times = [r.ms for r in rows]
    out["latency_ms"] = {"p50": percentile(times, 50), "p95": percentile(times, 95),
                         "n": len(times)}  # fmt: skip
    return out


def hardware() -> dict[str, Any]:
    return {"cpu": platform.processor(), "logical_cpus": os.cpu_count(),
            "system": platform.platform(), "python": platform.python_version()}  # fmt: skip


def write_report(name: str, report: dict[str, Any]) -> Path:
    REPORTS.mkdir(exist_ok=True)
    path = REPORTS / f"{name}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8",
                    newline="\n")  # fmt: skip
    return path


def loaded(stage: Stage, model: str) -> tuple[Embedder | None, Reranker | None]:
    embedder = reranker = None
    if stage not in ("R0", "R1"):
        from synapse.retrieval.embedder import load_embedder

        embedder = load_embedder(model)
    if stage == "R5":
        from synapse.retrieval.rerank import CrossEncoderReranker

        reranker = CrossEncoderReranker()
    return embedder, reranker


async def run(args: argparse.Namespace) -> None:
    stage: Stage = args.stage
    code = code_checksum()
    model = args.model if stage not in ("R0", "R1") else ""
    run_id = "-".join(
        x for x in (datetime.now(UTC).date().isoformat(), code, stage, model.split("/")[-1]) if x
    )
    check_split(args.split, confirm=args.confirm, log=REPORTS / "test-split-runs.log",
                run_id=run_id)  # fmt: skip
    questions = load_questions(args.split)
    try:
        world = await build(Settings())
        embedder, reranker = loaded(stage, model)
        embedding: dict[str, Any] | None = None
        if embedder is not None:
            from synapse.retrieval.index import embed_missing

            started = time.perf_counter()
            count = await embed_missing(world.org_id, embedder)
            embedding = {"model": embedder.name, "revision": embedder.revision,
                         "dimension": embedder.dimension, "chunks_encoded_now": count,
                         "seconds": round(time.perf_counter() - started, 1)}  # fmt: skip
        await measure(world, questions[:3], stage, embedder=embedder, reranker=reranker)  # warm up
        config = RetrievalConfig()
        rows = await measure(world, questions, stage, embedder=embedder, reranker=reranker,
                             config=config)  # fmt: skip
    finally:
        await dispose_engines()

    summary = summarise(rows)
    verified = sum(q.verified_by is not None for q in questions)
    report = {
        "run": run_id,
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stage": stage,
        "split": args.split,
        "questions": {"total": len(questions), "verified_by_a_person": verified},
        "corpus_checksum": world.corpus,
        "code_checksum": code,
        "embedding": embedding,
        "reranker": None,
        "config": asdict(config),
        "decisions": "synthetic company only, from FACTS.yaml, approved by a script",
        "hardware": hardware(),
        "results": summary,
        "rows": [asdict(r) for r in rows],
    }
    if stage == "R5":
        from synapse.retrieval.rerank import RERANKER, TOP

        report["reranker"] = {"model": RERANKER[0], "revision": RERANKER[1], "top": TOP}
    path = write_report(f"{run_id}-{args.split}", report)
    print(f"{stage} {model} {args.split}: {verified} of {len(questions)} questions verified")
    for name, value in summary.items():
        if "recall_at_5" in value:
            r, e = value["recall_at_5"], value.get("evidence_recall")
            line = f"  {name:26} n={r['n']:<3} recall@5 {r['mean']:.3f} {r['ci95']}"
            print(line + (f"  evidence {e['mean']:.3f}" if e else ""))
    print(f"  latency p50 {summary['latency_ms']['p50']} ms, p95 {summary['latency_ms']['p95']} ms")
    print(f"  {path.relative_to(ROOT.parent)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=get_args(Stage), default="R1")
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--model", default="intfloat/multilingual-e5-small")
    parser.add_argument("--confirm", default="")
    args = parser.parse_args()
    use_evaluation_database()
    if sys.platform == "win32":  # psycopg async cannot use the Proactor loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
