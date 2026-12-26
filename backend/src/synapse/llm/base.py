"""The LLM contract: one call, `structured`, that returns a validated Pydantic object.

Errors carry a short code and never any prompt, source text or model output, so they are
safe to log and to store in the database.
"""

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel

# Part of `extractor_version`. Raise it when the text that wraps every prompt changes.
PROTOCOL_VERSION = "1"


class LLMError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class DataPolicyError(LLMError):
    """The provider may train on its inputs and the organisation does not allow that."""

    def __init__(self) -> None:
        super().__init__("training_not_allowed")


class InputTooLong(LLMError):
    """Input plus output would not fit the context window. Nothing was sent."""

    def __init__(self) -> None:
        super().__init__("input_too_long")


class ExtractionFailed(LLMError):
    """The model answered, but not with a usable object."""


class ProviderRejected(LLMError):
    """The provider refused the request (e.g. 401). Repeating it will not help."""


class ProviderUnavailable(LLMError):
    """Timeouts, server errors or a long rate limit. Trying again later may work."""

    def __init__(self, code: str, retry_after: float | None = None) -> None:
        super().__init__(code)
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class Usage:
    """Token counts, or None where the provider does not report them."""

    input_tokens: int | None = None
    output_tokens: int | None = None

    def __add__(self, other: "Usage") -> "Usage":
        def add(a: int | None, b: int | None) -> int | None:
            return None if a is None or b is None else a + b

        return Usage(
            add(self.input_tokens, other.input_tokens),
            add(self.output_tokens, other.output_tokens),
        )


@dataclass(frozen=True, slots=True)
class LLMResult[T: BaseModel]:
    value: T
    usage: Usage
    latency_ms: int
    extractor_version: str  # model + hash of the prompt and schema
    cached: bool = False


class LLMClient(Protocol):
    @property
    def model(self) -> str: ...
    @property
    def context_window(self) -> int: ...

    async def structured[T: BaseModel](
        self, *, system: str, data: str, schema: type[T], max_tokens: int
    ) -> LLMResult[T]:
        """`system` holds our instructions. `data` is untrusted source text."""
        ...


def enforce_data_policy(*, trains_on_input: bool, allow_training: bool) -> None:
    if trains_on_input and not allow_training:
        raise DataPolicyError


def estimate_tokens(text: str) -> int:
    """A deliberately high guess, used only to refuse input that might not fit.

    Tokenisers differ per model. Roughly, English takes 4 characters per token and Japanese
    about 1, so this assumes 2.5 and 0.67.
    """
    ascii_count = sum(1 for ch in text if ch.isascii())
    return math.ceil(ascii_count / 2.5 + (len(text) - ascii_count) * 1.5)


# Not every provider's strict mode supports these. Pydantic still enforces them on the reply.
_DROPPED = {
    "title", "default", "format", "pattern", "examples",
    "minLength", "maxLength", "minItems", "maxItems", "uniqueItems",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
}  # fmt: skip
_KEPT = {"type", "description", "enum"}


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON Schema in the small subset that every provider understands.

    References are inlined, objects are closed and every property is required. Anything else,
    such as an optional field (`anyOf`), is a programming error and raises TypeError.
    """
    root = model.model_json_schema()
    definitions: dict[str, Any] = root.pop("$defs", {})

    def convert(node: dict[str, Any], seen: tuple[str, ...]) -> dict[str, Any]:
        if "$ref" in node:
            name = str(node["$ref"]).rsplit("/", 1)[-1]
            if name in seen:
                raise TypeError(f"{model.__name__}: recursive schemas are not supported")
            target = convert(definitions[name], (*seen, name))
            if "description" in node:
                target["description"] = node["description"]
            return target
        out: dict[str, Any] = {}
        for key, value in node.items():
            if key == "properties":
                out["properties"] = {name: convert(sub, seen) for name, sub in value.items()}
            elif key == "items":
                out["items"] = convert(value, seen)
            elif key == "const":
                out["enum"] = [value]
            elif key in _KEPT:
                out[key] = value
            elif key not in _DROPPED and key not in {"required", "additionalProperties"}:
                raise TypeError(f"{model.__name__}: {key!r} is not supported in an LLM schema")
        if out.get("type") == "object":
            if "properties" not in out:
                raise TypeError(f"{model.__name__}: free-form objects are not supported")
            out["required"] = list(out["properties"])
            out["additionalProperties"] = False
        return out

    return convert(root, ())


def extractor_version(model: str, system: str, schema: type[BaseModel]) -> str:
    material = json.dumps([PROTOCOL_VERSION, system, strict_schema(schema)], ensure_ascii=False)
    return f"{model}@{hashlib.sha256(material.encode()).hexdigest()[:12]}"
