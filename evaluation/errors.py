"""Where search ranks the labelled passages it misses, and what stands before them.

    make eval-errors MODEL=...

Development questions only. Reading the failures of the test questions would spoil them.
"""

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from typing import Any

from evaluation.corpus import build, code_checksum
from evaluation.metrics import FOUND, overlap
from evaluation.runner import loaded, use_evaluation_database, write_report
from evaluation.schema import load_questions
from synapse.config import Settings
from synapse.db.session import dispose_engines, tenant_session
from synapse.domain.spans import Span
from synapse.retrieval.index import embed_missing
from synapse.retrieval.pipeline import retrieve
from synapse.retrieval.types import Stage

STAGES: tuple[Stage, ...] = ("R3", "R2", "R1")
DEPTH = 30


async def run(model: str) -> None:
    rows: list[dict[str, Any]] = []
    try:
        world = await build(Settings())
        embedder, _ = loaded("R3", model)
        if embedder is not None:
            await embed_missing(world.org_id, embedder)
        for q in load_questions("dev"):
            if q.should_abstain:
                continue
            row: dict[str, Any] = {"id": q.id, "category": q.category, "question": q.question}
            for stage in STAGES:
                async with tenant_session(world.org_id, world.users[q.asked_by], "app") as s:
                    found = await retrieve(s, q.question, stage, k=DEPTH, embedder=embedder)
                places = [(world.documents[c.document_id], Span(c.start, c.end))
                          for c in found.chunks]  # fmt: skip
                row[stage] = {
                    # For each labelled passage, its rank. None: not among the first 30.
                    "ranks": [
                        next((n for n, p in enumerate(places, 1)
                              if overlap((w.document, w.span), p) >= FOUND), None)
                        for w in q.passages
                    ],
                    "first_five": [
                        f"{world.documents[c.document_id]} > {c.heading_path.split(' > ')[-1]}"
                        for c in found.chunks[:5]
                    ],
                }  # fmt: skip
            if any(n is None or n > 5 for n in row["R3"]["ranks"]):
                rows.append(row)
                print(q.id, {stage: row[stage]["ranks"] for stage in STAGES})
    finally:
        await dispose_engines()
    path = write_report(f"{datetime.now(UTC).date()}-errors-{model.split('/')[-1]}", {
        "at": datetime.now(UTC).isoformat(timespec="seconds"), "model": model, "split": "dev",
        "code_checksum": code_checksum(), "corpus_checksum": world.corpus, "missed": rows,
    })  # fmt: skip
    print(path.name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="cl-nagoya/ruri-v3-130m")
    args = parser.parse_args()
    use_evaluation_database()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args.model))


if __name__ == "__main__":
    main()
