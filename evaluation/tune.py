"""Tunes four retrieval parameters on the dev split only, with at most 50 trials.

    make tune

Forty questions are easy to overfit, so the result is a suggestion. The defaults stay unless
the gain is larger than the uncertainty of the measurement (see ADR-0006).
"""

import argparse
import asyncio
import sys
from dataclasses import asdict, replace
from datetime import UTC, datetime
from typing import Any

from evaluation.corpus import build
from evaluation.metrics import bootstrap_mean
from evaluation.runner import code_checksum, loaded, measure, use_evaluation_database, write_report
from evaluation.schema import load_questions
from synapse.config import Settings
from synapse.db.session import dispose_engines
from synapse.retrieval.index import embed_missing
from synapse.retrieval.types import Embedder, RetrievalConfig, Stage


class Remembering:
    """Encodes each question once. The trials change the ranking, never the vectors."""

    def __init__(self, embedder: Embedder) -> None:
        self._embedder = embedder
        self._seen: dict[str, list[float]] = {}
        self.name, self.revision = embedder.name, embedder.revision
        self.dimension = embedder.dimension

    def encode_query(self, text: str) -> list[float]:
        if text not in self._seen:
            self._seen[text] = self._embedder.encode_query(text)
        return self._seen[text]

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embedder.encode_documents(texts)


async def run(stage: Stage, model: str, trials: int) -> None:
    import optuna

    optuna.logging.set_verbosity(optuna.logging.WARNING)
    questions = [q for q in load_questions("dev") if not q.should_abstain]
    world = await build(Settings())
    plain, _ = loaded(stage, model)
    embedder = Remembering(plain) if plain else None
    if embedder:
        await embed_missing(world.org_id, embedder)

    async def scores(config: RetrievalConfig) -> list[float]:
        rows = await measure(world, questions, stage, embedder=embedder, config=config,
                             evidence=False)  # fmt: skip
        # Recall first. The rank only separates settings with equal recall.
        return [(r.recall5 or 0.0) + 0.01 * (r.rr or 0.0) for r in rows]

    default = RetrievalConfig()
    before = await scores(default)
    study = optuna.create_study(direction="maximize", sampler=optuna.samplers.TPESampler(seed=0))
    study.enqueue_trial({"rrf_k": default.rrf_k, "depth": default.depth, "k1": default.k1,
                         "b": default.b})  # fmt: skip
    for _ in range(trials):
        trial = study.ask()
        config = replace(
            default,
            rrf_k=trial.suggest_int("rrf_k", 5, 120),
            depth=trial.suggest_int("depth", 10, 80),
            k1=trial.suggest_float("k1", 0.6, 2.4),
            b=trial.suggest_float("b", 0.0, 1.0),
        )
        values = await scores(config)
        study.tell(trial, sum(values) / len(values))
    best = replace(default, **study.best_params)
    after = await scores(best)
    await dispose_engines()

    gains = [a - b for a, b in zip(after, before, strict=True)]
    low, high = bootstrap_mean(gains)  # paired: the same questions before and after
    report: dict[str, Any] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "stage": stage, "model": model if plain else None, "split": "dev", "trials": trials,
        "questions": len(questions), "code_checksum": code_checksum(),
        "default": asdict(default), "default_score": round(sum(before) / len(before), 4),
        "best": asdict(best), "best_score": round(sum(after) / len(after), 4),
        "gain": round(sum(gains) / len(gains), 4), "gain_ci95": [round(low, 4), round(high, 4)],
        "keep_defaults": low <= 0,
    }  # fmt: skip
    path = write_report(f"{datetime.now(UTC).date()}-tuning-{stage}", report)
    print({k: report[k] for k in ("default_score", "best_score", "gain", "gain_ci95", "best",
                                  "keep_defaults")}, path.name)  # fmt: skip


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", choices=("R1", "R3"), default="R3")
    parser.add_argument("--model", default="cl-nagoya/ruri-v3-130m")
    parser.add_argument("--trials", type=int, default=50, choices=range(1, 51), metavar="1-50")
    args = parser.parse_args()
    use_evaluation_database()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args.stage, args.model, args.trials))


if __name__ == "__main__":
    main()
