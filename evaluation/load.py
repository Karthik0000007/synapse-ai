"""Measures search latency with several people asking at once, on a small and a large corpus.

    make load-test                       (BM25)
    make load-test LOAD_MODEL=intfloat/...    (vectors, fusion and graph as well)

The large corpus repeats the evaluation corpus. Every word is then in many documents, which
is harder for BM25 than real text of the same size. Generation is not part of this test: its
time depends on the provider and is measured by `make eval-answers`.
"""

import argparse
import asyncio
import sys
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import create_engine, text

from evaluation.corpus import World, build
from evaluation.metrics import percentile
from evaluation.runner import code_checksum, hardware, loaded, use_evaluation_database, write_report
from evaluation.schema import load_questions
from synapse.config import Settings
from synapse.db.session import dispose_engines, tenant_session
from synapse.retrieval.pipeline import retrieve
from synapse.retrieval.types import Embedder, Stage

_COPY = """
CREATE TEMP TABLE d ON COMMIT DROP AS
  SELECT s.id AS old, gen_random_uuid() AS new, n
  FROM source_documents s, generate_series(1, :copies) n WHERE s.organization_id = :source;
INSERT INTO source_documents (id, organization_id, repository_id, source_type, external_key,
                              url, title, raw_content, checksum, language)
  SELECT d.new, :target, :repo, source_type, external_key || '#' || n, url, title, raw_content,
         checksum, language FROM d JOIN source_documents s ON s.id = d.old;
CREATE TEMP TABLE c ON COMMIT DROP AS
  SELECT c.id AS old, gen_random_uuid() AS new, d.new AS document
  FROM document_chunks c JOIN d ON d.old = c.document_id;
INSERT INTO document_chunks (id, organization_id, document_id, ordinal, heading_path,
                             start_offset, end_offset, content, token_count)
  SELECT c.new, :target, c.document, ordinal, heading_path, start_offset, end_offset, content,
         token_count FROM c JOIN document_chunks o ON o.id = c.old;
INSERT INTO term_postings (organization_id, chunk_id, term, tf)
  SELECT :target, c.new, term, tf FROM c JOIN term_postings p ON p.chunk_id = c.old;
INSERT INTO embeddings (organization_id, chunk_id, model_id, embedding)
  SELECT :target, c.new, model_id, embedding FROM c JOIN embeddings e ON e.chunk_id = c.old
"""


def enlarge(settings: Settings, world: World, copies: int) -> UUID:
    """An organisation with the corpus repeated `copies` times. Built again for each run."""
    owner = create_engine(settings.database_url("owner"))
    with owner.begin() as conn:
        conn.execute(text("DELETE FROM organizations WHERE name LIKE 'load test %'"))
        target: UUID = conn.execute(
            text("INSERT INTO organizations (name) VALUES (:n) RETURNING id"),
            {"n": f"load test {copies}"},
        ).scalar_one()
        conn.execute(
            text(
                "INSERT INTO memberships (organization_id, user_id, role) VALUES (:o, :u, 'member')"
            ),
            {"o": target, "u": world.users["member"]},
        )
        repo = conn.execute(
            text("INSERT INTO repositories (organization_id, provider, external_id, "
                 "processing_purpose) VALUES (:o, 'upload', 'load', 'load test') RETURNING id"),
            {"o": target},
        ).scalar_one()  # fmt: skip
        values = {"copies": copies, "source": world.org_id, "target": target, "repo": repo}
        for statement in _COPY.split(";"):
            conn.execute(text(statement), values)
    with owner.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        conn.execute(text("ANALYZE"))
    owner.dispose()
    return target


async def size_of(org_id: UUID, user: UUID) -> dict[str, int]:
    async with tenant_session(org_id, user, "app") as s:
        row = await s.execute(
            text("SELECT (SELECT count(*) FROM source_documents), "
                 "(SELECT count(*) FROM document_chunks), (SELECT count(*) FROM term_postings)")
        )  # fmt: skip
        documents, chunks, postings = row.one()
    return {"documents": documents, "chunks": chunks, "postings": postings}


async def storm(
    org_id: UUID, user: UUID, questions: list[str], stage: Stage, embedder: Embedder | None,
    people: int, requests: int,
) -> dict[str, Any]:  # fmt: skip
    """`people` ask without pause until `requests` questions are answered."""
    waiting = iter([questions[i % len(questions)] for i in range(requests)])
    total: list[float] = []
    parts: dict[str, list[float]] = {}

    async def person() -> None:
        for question in waiting:
            started = time.perf_counter()
            async with tenant_session(org_id, user, "app") as s:
                found = await retrieve(s, question, stage, embedder=embedder)
            total.append((time.perf_counter() - started) * 1000)
            for part, ms in found.timings_ms.items():
                parts.setdefault(part, []).append(ms)

    started = time.perf_counter()
    await asyncio.gather(*(person() for _ in range(people)))
    seconds = time.perf_counter() - started
    return {
        "people": people, "requests": len(total),
        "per_second": round(len(total) / seconds, 1),
        "p50_ms": percentile(total, 50), "p95_ms": percentile(total, 95),
        "parts": {k: {"p50_ms": percentile(v, 50), "p95_ms": percentile(v, 95)}
                  for k, v in parts.items()},
    }  # fmt: skip


async def run(args: argparse.Namespace) -> None:
    settings = Settings()
    stage: Stage = "R4" if args.model else "R1"
    questions = [q.question for q in load_questions("dev")]
    try:
        world = await build(settings)
        embedder, _ = loaded(stage, args.model)
        if embedder is not None:
            from synapse.retrieval.index import embed_missing

            await embed_missing(world.org_id, embedder)
        user = world.users["member"]
        large = await asyncio.to_thread(enlarge, settings, world, args.copies)
        results = []
        for org_id in (world.org_id, large):
            size = await size_of(org_id, user)
            await storm(org_id, user, questions, stage, embedder, 1, 10)  # warm up
            for people in (1, 5, 10):
                cell = await storm(org_id, user, questions, stage, embedder, people, args.requests)
                results.append(size | cell)
                print(f"{stage} {size['chunks']:>6} chunks, {people:>2} at once: "
                      f"p50 {cell['p50_ms']} ms, p95 {cell['p95_ms']} ms, "
                      f"{cell['per_second']}/s")  # fmt: skip
    finally:
        await dispose_engines()
    name = f"{datetime.now(UTC).date()}-load-{stage}" + (
        f"-{args.model.split('/')[-1]}" if args.model else ""
    )
    path = write_report(name, {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stage": stage, "model": args.model or None, "code_checksum": code_checksum(),
        "corpus_checksum": world.corpus, "copies": args.copies,
        "hardware": hardware(), "conditions": args.note or None, "results": results,
    })  # fmt: skip
    print(path.name)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="", help="embedding model; empty: BM25 only")
    parser.add_argument("--copies", type=int, default=40)
    parser.add_argument("--requests", type=int, default=100, help="per measurement")
    parser.add_argument("--note", default="", help="what else ran on the machine")
    args = parser.parse_args()
    use_evaluation_database()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
