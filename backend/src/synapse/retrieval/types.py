"""Shared types of the retrieval stages."""

from dataclasses import dataclass
from typing import Literal, Protocol
from uuid import UUID

# R0 full text · R1 BM25 · R2 vectors · R3 R1+R2 fused · R4 R3 + graph · R5 R4 + reranking
Stage = Literal["R0", "R1", "R2", "R3", "R4", "R5"]


@dataclass(frozen=True, slots=True)
class Hit:
    chunk_id: UUID
    score: float


@dataclass(frozen=True, slots=True)
class RetrievalConfig:
    k1: float = 1.2
    b: float = 0.75
    rrf_k: int = 60
    depth: int = 50  # candidates taken from each ranking before fusion
    max_expanded: int = 10  # decisions added through the graph


class Embedder(Protocol):
    """Queries and documents are encoded differently by most models."""

    @property
    def name(self) -> str: ...
    @property
    def revision(self) -> str: ...
    @property
    def dimension(self) -> int: ...

    def encode_query(self, text: str) -> list[float]: ...
    def encode_documents(self, texts: list[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    def scores(self, query: str, passages: list[str]) -> list[float]: ...
