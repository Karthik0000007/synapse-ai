"""R5: a cross-encoder reads the question and each passage together. Slow, so it only orders
the best candidates, and its time is reported separately (ADR-0006)."""

from typing import Any

# A small Japanese model (MIT) that a laptop CPU can run. BAAI/bge-reranker-v2-m3 is the larger
# multilingual candidate.
RERANKER = ("hotchpotch/japanese-reranker-tiny-v2", "ba95175a4d53058816b971f31929f10c5cad8560")
TOP = 20


class CrossEncoderReranker:
    def __init__(self) -> None:
        from sentence_transformers import CrossEncoder

        name, revision = RERANKER
        self._model: Any = CrossEncoder(name, revision=revision, device="cpu")

    def scores(self, query: str, passages: list[str]) -> list[float]:
        return [float(s) for s in self._model.predict([(query, p) for p in passages])]
