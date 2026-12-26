"""A circuit breaker and measurements around each provider.

After several failures in a row the provider is left alone for a while: questions then get
their search results at once, instead of after a long wait. Each process keeps its own count.
"""

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel

from synapse.llm.base import LLMClient, LLMError, LLMResult, ProviderUnavailable
from synapse.observability.logging import get_logger
from synapse.observability.metrics import LLM_SECONDS, LLM_TOKENS
from synapse.observability.tracing import span

log = get_logger(__name__)

FAILURES_TO_OPEN = 5
OPEN_SECONDS = 60.0


@dataclass(slots=True)
class Circuit:
    failures: int = 0
    open_until: float = 0.0


_circuits: dict[str, Circuit] = {}


class GuardedClient:
    def __init__(
        self,
        inner: LLMClient,
        provider: str,
        *,
        clock: Callable[[], float] = time.monotonic,
        circuits: dict[str, Circuit] | None = None,
    ) -> None:
        self.model = inner.model
        self.context_window = inner.context_window
        self._inner = inner
        self._provider = provider
        self._clock = clock
        self._circuit = (_circuits if circuits is None else circuits).setdefault(
            f"{provider}:{inner.model}", Circuit()
        )

    def _failed(self) -> None:
        circuit = self._circuit
        circuit.failures += 1
        if circuit.failures >= FAILURES_TO_OPEN:
            circuit.open_until = self._clock() + OPEN_SECONDS
            log.error("llm_circuit_open", provider=self._provider, failures=circuit.failures)

    async def structured[T: BaseModel](
        self, *, system: str, data: str, schema: type[T], max_tokens: int
    ) -> LLMResult[T]:
        circuit = self._circuit
        started = self._clock()
        if circuit.open_until > started:
            raise ProviderUnavailable("circuit_open", circuit.open_until - started)
        if circuit.failures >= FAILURES_TO_OPEN:
            # One request tries again. The others keep waiting until it has an answer.
            circuit.open_until = started + OPEN_SECONDS
        outcome = "cancelled"
        try:
            with span("llm.request", provider=self._provider, model=self.model):
                result = await self._inner.structured(
                    system=system, data=data, schema=schema, max_tokens=max_tokens
                )
        except ProviderUnavailable as exc:
            outcome = exc.code
            self._failed()
            raise
        except asyncio.CancelledError:  # the caller's own time limit
            self._failed()
            raise
        except LLMError as exc:  # it answered, so it is reachable
            outcome = exc.code
            circuit.failures, circuit.open_until = 0, 0.0
            raise
        else:
            outcome = "ok"
            circuit.failures, circuit.open_until = 0, 0.0
        finally:
            LLM_SECONDS.labels(self._provider, outcome).observe(self._clock() - started)
        for direction, count in (
            ("input", result.usage.input_tokens),
            ("output", result.usage.output_tokens),
        ):
            if count:
                LLM_TOKENS.labels(self._provider, direction).inc(count)
        return result
