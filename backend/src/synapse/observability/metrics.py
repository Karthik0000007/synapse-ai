"""Prometheus metrics. Labels hold fixed words only: no ids, names, questions or addresses.

The worker runs several processes. With PROMETHEUS_MULTIPROC_DIR set, each writes its numbers
to a file there and `registry()` adds them up.
"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from time import perf_counter

if "PROMETHEUS_MULTIPROC_DIR" in os.environ:  # must exist before the library is imported
    Path(os.environ["PROMETHEUS_MULTIPROC_DIR"]).mkdir(parents=True, exist_ok=True)

from prometheus_client import REGISTRY, CollectorRegistry, Counter, Histogram, multiprocess

_FAST = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
_SLOW = (0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300)

HTTP_SECONDS = Histogram(
    "synapse_http_request_seconds", "API requests", ["method", "route", "status"],
    buckets=(*_FAST, 30, 60),
)  # fmt: skip
RETRIEVAL_SECONDS = Histogram(
    "synapse_retrieval_seconds", "Search time by part", ["part"], buckets=_FAST
)
LLM_SECONDS = Histogram(
    "synapse_llm_request_seconds", "Model calls, retries included", ["provider", "outcome"],
    buckets=_SLOW,
)  # fmt: skip
LLM_TOKENS = Counter("synapse_llm_tokens_total", "Tokens as reported", ["provider", "direction"])
ANSWERS = Counter("synapse_answers_total", "Questions", ["outcome", "reason"])
DOCUMENTS = Counter("synapse_documents_total", "Imported documents", ["outcome"])
EXTRACTED = Counter("synapse_extracted_decisions_total", "Decisions read by the model", ["result"])
JOBS = Counter("synapse_jobs_total", "Finished import jobs", ["state"])


@contextmanager
def timed(histogram: Histogram, *labels: str) -> Iterator[None]:
    started = perf_counter()
    try:
        yield
    finally:
        histogram.labels(*labels).observe(perf_counter() - started)


def registry() -> CollectorRegistry:
    if "PROMETHEUS_MULTIPROC_DIR" not in os.environ:
        return REGISTRY
    combined = CollectorRegistry()
    multiprocess.MultiProcessCollector(combined)
    return combined
