"""The circuit breaker around a provider."""

import asyncio
from typing import Any

import pytest
from pydantic import BaseModel

from synapse.llm.base import ExtractionFailed, LLMResult, ProviderUnavailable, Usage
from synapse.llm.breaker import FAILURES_TO_OPEN, OPEN_SECONDS, Circuit, GuardedClient


class Out(BaseModel):
    ok: bool = True


class Provider:
    model = "m"
    context_window = 1000

    def __init__(self) -> None:
        self.error: BaseException | None = ProviderUnavailable("timeout")
        self.calls = 0

    async def structured(self, **_: Any) -> Any:
        self.calls += 1
        if self.error:
            raise self.error
        return LLMResult(Out(), Usage(1, 1), 1, "v")


class Setup:
    def __init__(self) -> None:
        self.now = 1000.0
        self.provider = Provider()
        self.circuits: dict[str, Circuit] = {}

    async def call(self) -> str:
        client = GuardedClient(self.provider, "p", clock=lambda: self.now, circuits=self.circuits)
        try:
            await client.structured(system="", data="", schema=Out, max_tokens=1)
        except (ProviderUnavailable, ExtractionFailed) as exc:
            return exc.code
        return "ok"


async def test_opens_then_tries_once_then_closes() -> None:
    s = Setup()
    assert [await s.call() for _ in range(FAILURES_TO_OPEN)] == ["timeout"] * FAILURES_TO_OPEN
    assert await s.call() == "circuit_open"
    assert s.provider.calls == FAILURES_TO_OPEN  # nothing was sent
    s.now += OPEN_SECONDS + 1
    assert await s.call() == "timeout"  # one try, and it is closed to everyone again
    assert await s.call() == "circuit_open"
    s.now += OPEN_SECONDS + 1
    s.provider.error = None
    assert [await s.call(), await s.call()] == ["ok", "ok"]


async def test_only_failures_in_a_row_count() -> None:
    s = Setup()
    for _ in range(3):
        for _ in range(FAILURES_TO_OPEN - 1):
            await s.call()
        s.provider.error = ExtractionFailed("invalid_output")  # bad output: it is reachable
        assert await s.call() == "invalid_output"
        s.provider.error = ProviderUnavailable("timeout")
    assert await s.call() == "timeout"


async def test_a_cancelled_call_counts_as_a_failure() -> None:
    s = Setup()
    s.provider.error = asyncio.CancelledError()
    for _ in range(FAILURES_TO_OPEN):
        with pytest.raises(asyncio.CancelledError):
            await s.call()
    assert await s.call() == "circuit_open"
