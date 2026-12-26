"""Asks the benchmark questions with a real model, and prepares the sheet for human scoring.

    make eval-answers SPLIT=dev

Measured here: abstention, right and wrong, and time. Not measured here: whether a passage
supports its claim, and faithfulness. Those need a person (docs/evaluation-methodology.md), so
the CSV sheet has empty columns for them.
"""

import argparse
import asyncio
import csv
import sys
from datetime import UTC, datetime
from typing import Any

from evaluation.corpus import build
from evaluation.metrics import percentile, wilson
from evaluation.runner import (
    REPORTS,
    check_split,
    code_checksum,
    hardware,
    loaded,
    use_evaluation_database,
    write_report,
)
from evaluation.schema import load_questions
from synapse.answering.service import ask
from synapse.config import Settings
from synapse.db.session import dispose_engines
from synapse.llm.factory import build_client
from synapse.retrieval.types import Stage


async def run(args: argparse.Namespace) -> None:
    settings = Settings()
    client = build_client(settings, allow_training=True)
    if client is None or settings.llm_provider == "fake":
        raise SystemExit("set SYNAPSE_LLM_PROVIDER to a real provider")
    model = client.model.replace(":", "-").split("/")[-1]
    run_id = f"{datetime.now(UTC).date()}-answers-{model}-{args.split}"
    check_split(args.split, confirm=args.confirm, log=REPORTS / "test-split-runs.log",
                run_id=run_id)  # fmt: skip
    questions = load_questions(args.split)
    if args.limit:
        questions = questions[:: max(1, len(questions) // args.limit)][: args.limit]
    stage: Stage = "R4" if args.model else "R1"
    embedder, _ = loaded(stage, args.model)
    rows: list[dict[str, Any]] = []
    try:
        world = await build(settings)
        for q in questions:
            result = await ask(world.org_id, world.users[q.asked_by], q.question,
                               make_client=lambda _: client, stage=stage, embedder=embedder,
                               timeout_s=args.timeout)  # fmt: skip
            retrieval = sum(v for k, v in result.timings_ms.items() if k != "generate")
            rows.append(
                {"id": q.id, "category": q.category, "should_abstain": q.should_abstain,
                 "outcome": result.outcome, "reason": result.reason,
                 "retrieval_ms": round(retrieval), "generate_ms": result.timings_ms.get("generate"),
                 "claims": [{"text": c.text, "kind": c.kind, "evidence": c.evidence_ids}
                            for c in result.answer.claims],
                 "evidence": {e.evidence_id: e.quote for e in result.evidence},
                 "question": q.question, "expected": q.facts}
            )  # fmt: skip
            print(q.id, result.outcome, len(result.answer.claims), result.reason or "", flush=True)
    finally:
        await dispose_engines()

    replied = [r for r in rows if r["outcome"] != "search_only"]
    silent = [r for r in replied if r["should_abstain"]]
    normal = [r for r in replied if not r["should_abstain"]]

    def share(chosen: list[dict[str, Any]]) -> dict[str, Any]:
        n = sum(r["outcome"] == "abstained" for r in chosen)
        return {"count": n, "of": len(chosen),
                "ci95": [round(x, 3) for x in wilson(n, len(chosen))]}  # fmt: skip

    times = [r["generate_ms"] for r in rows if r["generate_ms"] is not None]
    report = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provider": settings.llm_provider, "model": client.model, "stage": stage,
        "split": args.split, "questions": len(rows), "sample": bool(args.limit),
        "verified_by_a_person": sum(q.verified_by is not None for q in questions),
        "corpus_checksum": world.corpus, "code_checksum": code_checksum(),
        "hardware": hardware(),
        "correct_abstention": share(silent), "wrong_abstention": share(normal),
        "no_answer_from_the_model": len(rows) - len(replied),
        "generate_ms": {"p50": percentile(times, 50), "p95": percentile(times, 95),
                        "n": len(times)} if times else None,
        "rows": rows,
    }  # fmt: skip
    path = write_report(run_id, report)
    with (REPORTS / f"{run_id}-scoring.csv").open("w", encoding="utf-8-sig", newline="") as f:
        sheet = csv.writer(f)
        sheet.writerow(["question", "expected", "claim", "kind", "passages",
                        "passage supports claim (y/n)", "faithfulness (1-5)", "rater"])  # fmt: skip
        for r in rows:
            for c in r["claims"]:
                sheet.writerow([r["question"], r["expected"], c["text"], c["kind"],
                                "\n---\n".join(r["evidence"][i] for i in c["evidence"]),
                                "", "", ""])  # fmt: skip
    shown = ("correct_abstention", "wrong_abstention", "no_answer_from_the_model", "generate_ms")
    print({k: report[k] for k in shown}, path.name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--model", default="", help="embedding model; empty: BM25 and the graph")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--timeout", type=float, default=180.0)
    args = parser.parse_args()
    use_evaluation_database()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
