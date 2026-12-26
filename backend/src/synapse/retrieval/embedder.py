"""Embedding models, loaded with sentence-transformers (the optional `embeddings` extra).

Every model is pinned to a Hub commit. Each has its own way to mark queries and documents;
using a model without its prefixes quietly lowers its quality.
"""

import threading
from dataclasses import dataclass
from functools import lru_cache
from typing import Any


@dataclass(frozen=True, slots=True)
class ModelSpec:
    name: str
    revision: str
    dimension: int
    licence: str
    query_prefix: str = ""
    document_prefix: str = ""


MODELS: dict[str, ModelSpec] = {
    spec.name: spec
    for spec in (
        ModelSpec(
            "intfloat/multilingual-e5-small",
            "614241f622f53c4eeff9890bdc4f31cfecc418b3",
            384,
            "MIT",
            "query: ",
            "passage: ",
        ),
        ModelSpec(
            "cl-nagoya/ruri-v3-130m",
            "e3114c6ee10dbab8b4b235fbc6dcf9dd4d5ac1a6",
            512,
            "Apache-2.0",
            "検索クエリ: ",
            "検索文書: ",
        ),
        ModelSpec("BAAI/bge-m3", "5617a9f61b028005a4858fdac845db406aefb181", 1024, "MIT"),
    )
}


class SentenceTransformerEmbedder:
    def __init__(self, spec: ModelSpec) -> None:
        # Imported here: it takes seconds and hundreds of megabytes, and BM25 does not need it.
        from sentence_transformers import SentenceTransformer

        self._spec = spec
        self._model: Any = SentenceTransformer(spec.name, revision=spec.revision, device="cpu")
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return self._spec.name

    @property
    def revision(self) -> str:
        return self._spec.revision

    @property
    def dimension(self) -> int:
        return self._spec.dimension

    def _encode(self, texts: list[str]) -> list[list[float]]:
        with self._lock:
            vectors = self._model.encode(texts, normalize_embeddings=True, batch_size=8,
                                         show_progress_bar=False)  # fmt: skip
        return [[float(x) for x in v] for v in vectors]

    def encode_query(self, text: str) -> list[float]:
        return self._encode([self._spec.query_prefix + text])[0]

    def encode_documents(self, texts: list[str]) -> list[list[float]]:
        return self._encode([self._spec.document_prefix + t for t in texts])


@lru_cache(maxsize=1)
def load_embedder(name: str) -> SentenceTransformerEmbedder:
    if name not in MODELS:
        raise ValueError(f"unknown embedding model {name!r}; choose one of {sorted(MODELS)}")
    return SentenceTransformerEmbedder(MODELS[name])
