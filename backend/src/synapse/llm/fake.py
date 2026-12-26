"""A scripted model for tests and CI. It follows the same data rule as a real one."""

import contextlib
import json
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel, ValidationError

from synapse.llm.base import (
    ExtractionFailed,
    LLMResult,
    Usage,
    enforce_data_policy,
    extractor_version,
)

# (system, data, schema) -> the object to return, as plain data.
Script = Callable[[str, str, type[BaseModel]], dict[str, Any]]


class FakeLLM:
    def __init__(
        self,
        script: Script | None = None,
        *,
        model: str = "fake",
        context_window: int = 100_000,
        trains_on_input: bool = False,
        allow_training: bool = False,
    ) -> None:
        self.model = model
        self.context_window = context_window
        self.trains_on_input = trains_on_input
        self.allow_training = allow_training
        self.calls: list[tuple[str, str]] = []  # (system, data), for assertions
        self._script = script

    async def structured[T: BaseModel](
        self, *, system: str, data: str, schema: type[T], max_tokens: int
    ) -> LLMResult[T]:
        enforce_data_policy(
            trains_on_input=self.trains_on_input, allow_training=self.allow_training
        )
        self.calls.append((system, data))
        if self._script is None:
            raise ExtractionFailed("fake_without_script")
        raw = json.dumps(self._script(system, data, schema), ensure_ascii=False)
        value: T | None = None
        with contextlib.suppress(ValidationError):
            value = schema.model_validate_json(raw)
        if value is None:
            raise ExtractionFailed("invalid_output")
        return LLMResult(value, Usage(0, 0), 0, extractor_version(self.model, system, schema))
