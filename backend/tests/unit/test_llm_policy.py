"""LLM providers: the data rule, retries, repair, prompt separation and logging.

Every HTTP exchange goes through `httpx.MockTransport`; nothing here touches the network.
"""

import json
import logging
import traceback
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
from pydantic import BaseModel, SecretStr

from synapse.config import Settings
from synapse.llm.base import (
    DataPolicyError,
    ExtractionFailed,
    InputTooLong,
    LLMResult,
    ProviderRejected,
    ProviderUnavailable,
    estimate_tokens,
    extractor_version,
    strict_schema,
)
from synapse.llm.breaker import GuardedClient
from synapse.llm.cache import CachedClient
from synapse.llm.chat import MAX_RATE_LIMIT_WAIT_S, ChatClient
from synapse.llm.factory import build_client
from synapse.llm.fake import FakeLLM
from synapse.llm.ollama import OllamaClient
from synapse.llm.plamo import PlamoClient
from synapse.llm.sakura import SakuraClient

KEY = "sk-SYNAPSE-TEST-KEY-0123456789"
SYSTEM = "SYSTEM-INSTRUCTIONS extract decisions"
DATA = "SECRET-SOURCE-TEXT 監査ログにPostgreSQLを採用した。"


class Tag(BaseModel):
    kind: Literal["service", "technology"]
    name: str


class Answer(BaseModel):
    title: str
    tags: list[Tag]


GOOD = {"title": "Use PostgreSQL", "tags": [{"kind": "technology", "name": "PostgreSQL"}]}


def openai_reply(content: str, finish: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": content},
                         "finish_reason": finish}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        },
    )  # fmt: skip


def ollama_reply(content: str, done_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={"message": {"role": "assistant", "content": content}, "done": True,
              "done_reason": done_reason, "prompt_eval_count": 100, "eval_count": 20},
    )  # fmt: skip


Step = httpx.Response | Exception


class Server:
    """Plays a list of responses, then repeats the last one. Records every request."""

    def __init__(self, *steps: Step) -> None:
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps[min(len(self.requests), len(self.steps)) - 1]
        if isinstance(step, Exception):
            raise step
        return step

    def body(self, index: int = -1) -> dict[str, Any]:
        return dict(json.loads(self.requests[index].content))


class Clock:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def plamo(server: Server, clock: Clock | None = None, **kwargs: Any) -> PlamoClient:
    options: dict[str, Any] = {"plan": "standard", "allow_training": False, **kwargs}
    return PlamoClient(
        SecretStr(KEY), transport=httpx.MockTransport(server),
        sleep=(clock or Clock()).sleep, jitter=lambda: 0.5, **options,
    )  # fmt: skip


async def ask(client: Any, data: str = DATA, max_tokens: int = 500) -> LLMResult[Answer]:
    result: LLMResult[Answer] = await client.structured(
        system=SYSTEM, data=data, schema=Answer, max_tokens=max_tokens
    )
    return result


# ------------------------------------------------------------------ data rule


async def test_training_provider_refused_before_any_network_call() -> None:
    server = Server(openai_reply(json.dumps(GOOD)))
    with pytest.raises(DataPolicyError):
        await ask(plamo(server, plan="free", allow_training=False))
    assert server.requests == []


async def test_training_provider_allowed_when_organisation_opts_in() -> None:
    server = Server(openai_reply(json.dumps(GOOD)))
    result = await ask(plamo(server, plan="free", allow_training=True))
    assert result.value == Answer.model_validate(GOOD)


async def test_non_training_plan_needs_no_opt_in() -> None:
    server = Server(openai_reply(json.dumps(GOOD)))
    assert (await ask(plamo(server, plan="standard"))).value.title == "Use PostgreSQL"


async def test_fake_obeys_the_same_rule() -> None:
    fake = FakeLLM(lambda _s, _d, _t: GOOD, trains_on_input=True, allow_training=False)
    with pytest.raises(DataPolicyError):
        await ask(fake)
    assert fake.calls == []


def test_plan_defaults_to_the_strict_reading() -> None:
    assert Settings(_env_file=None).plamo_plan == "free"  # type: ignore[call-arg]


# ------------------------------------------------------------------ result


async def test_result_carries_usage_latency_and_version() -> None:
    server = Server(openai_reply(json.dumps(GOOD)))
    client = plamo(server)
    result = await ask(client)
    assert (result.usage.input_tokens, result.usage.output_tokens) == (100, 20)
    assert result.latency_ms >= 0
    assert result.extractor_version == extractor_version(client.model, SYSTEM, Answer)
    assert result.extractor_version.startswith("plamo-3.1-prime@")


def test_version_changes_with_model_prompt_and_schema() -> None:
    versions = {
        extractor_version("m1", SYSTEM, Answer),
        extractor_version("m2", SYSTEM, Answer),
        extractor_version("m1", SYSTEM + ".", Answer),
        extractor_version("m1", SYSTEM, Tag),
    }
    assert len(versions) == 4


# ------------------------------------------------------------------ retries


async def test_429_waits_for_retry_after() -> None:
    server = Server(httpx.Response(429, headers={"Retry-After": "7"}),
                    openai_reply(json.dumps(GOOD)))  # fmt: skip
    clock = Clock()
    await ask(plamo(server, clock))
    assert clock.sleeps == [7.0]
    assert len(server.requests) == 2


async def test_429_accepts_an_http_date() -> None:
    when = format_datetime(datetime.now(UTC) + timedelta(seconds=30), usegmt=True)
    server = Server(httpx.Response(429, headers={"Retry-After": when}),
                    openai_reply(json.dumps(GOOD)))  # fmt: skip
    clock = Clock()
    await ask(plamo(server, clock))
    assert len(clock.sleeps) == 1
    assert 20 < clock.sleeps[0] <= 30


async def test_429_hands_over_when_the_wait_is_too_long() -> None:
    wait = MAX_RATE_LIMIT_WAIT_S + 1
    server = Server(httpx.Response(429, headers={"Retry-After": str(wait)}))
    clock = Clock()
    with pytest.raises(ProviderUnavailable) as err:
        await ask(plamo(server, clock))
    assert err.value.code == "rate_limited"
    assert err.value.retry_after == wait
    assert clock.sleeps == []


async def test_endless_429_is_bounded() -> None:
    server = Server(httpx.Response(429, headers={"Retry-After": "0"}))
    clock = Clock()
    with pytest.raises(ProviderUnavailable):
        await ask(plamo(server, clock))
    assert sum(clock.sleeps) <= MAX_RATE_LIMIT_WAIT_S


async def test_timeout_is_retried_twice_with_jitter() -> None:
    server = Server(httpx.ReadTimeout("slow"))
    clock = Clock()
    with pytest.raises(ProviderUnavailable) as err:
        await ask(plamo(server, clock))
    assert err.value.code == "timeout"
    assert len(server.requests) == 3
    assert clock.sleeps == [1.0, 2.0]  # base 1 s and 2 s, times (0.5 + jitter 0.5)


async def test_recovers_after_a_timeout_and_a_server_error() -> None:
    server = Server(httpx.ReadTimeout("slow"), httpx.Response(503),
                    openai_reply(json.dumps(GOOD)))  # fmt: skip
    assert (await ask(plamo(server))).value.title == "Use PostgreSQL"


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_client_errors_are_not_retried(status: int) -> None:
    server = Server(httpx.Response(status, json={"error": {"message": f"echo: {DATA}"}}))
    with pytest.raises(ProviderRejected) as err:
        await ask(plamo(server))
    assert err.value.code == f"http_{status}"
    assert "SECRET-SOURCE-TEXT" not in str(err.value)
    assert len(server.requests) == 1


# ------------------------------------------------------------------ repair


@pytest.mark.parametrize("bad", ["not json at all", '{"title": "x"}', '{"title": 1, "tags": []}'])
async def test_malformed_output_gets_one_repair(bad: str) -> None:
    server = Server(openai_reply(bad), openai_reply(json.dumps(GOOD)))
    result = await ask(plamo(server))
    assert result.value == Answer.model_validate(GOOD)
    assert result.usage.input_tokens == 200  # both calls are counted
    assert len(server.requests) == 2


async def test_second_malformed_output_fails() -> None:
    server = Server(openai_reply("not json at all"))
    with pytest.raises(ExtractionFailed) as err:
        await ask(plamo(server))
    assert err.value.code == "invalid_output"
    assert len(server.requests) == 2


async def test_truncated_output_is_not_repaired() -> None:
    server = Server(openai_reply('{"title": "Use Post', finish="length"))
    with pytest.raises(ExtractionFailed) as err:
        await ask(plamo(server))
    assert err.value.code == "output_truncated"
    assert len(server.requests) == 1


async def test_fenced_json_is_accepted() -> None:
    server = Server(openai_reply(f"```json\n{json.dumps(GOOD)}\n```"))
    assert (await ask(plamo(server))).value.title == "Use PostgreSQL"
    assert len(server.requests) == 1


# ------------------------------------------------------------------ prompt separation


async def test_data_never_reaches_the_system_message() -> None:
    server = Server(openai_reply("broken"), openai_reply(json.dumps(GOOD)))
    await ask(plamo(server))
    for index in range(2):  # the repair request too
        messages = server.body(index)["messages"]
        system = [m["content"] for m in messages if m["role"] == "system"]
        assert len(system) == 1
        assert SYSTEM in system[0]
        assert "SECRET-SOURCE-TEXT" not in system[0]
        assert DATA in messages[1]["content"]
        assert SYSTEM not in messages[1]["content"]


async def test_data_markers_are_random_per_call() -> None:
    server = Server(openai_reply(json.dumps(GOOD)))
    client = plamo(server)
    await ask(client)
    await ask(client)
    first, second = (server.body(i)["messages"][1]["content"] for i in range(2))
    assert first != second


async def test_data_markers_are_removed_from_the_reply() -> None:
    """A small model copies them into its quotes, which would then not be found in the text."""

    def copies(request: httpx.Request) -> httpx.Response:
        prompt = json.loads(request.content)["messages"][1]["content"]
        opening, *_, closing = prompt.split("\n")
        return openai_reply(json.dumps({**GOOD, "title": f"{opening}\nUse PostgreSQL\n{closing}"}))

    client = PlamoClient(SecretStr(KEY), plan="standard", allow_training=False,
                         transport=httpx.MockTransport(copies))  # fmt: skip
    assert (await ask(client)).value.title == "Use PostgreSQL"


# ------------------------------------------------------------------ nothing leaks


async def test_no_content_or_key_in_logs_or_tracebacks(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    bad = '{"title": "MODEL-OUTPUT-TEXT"}'
    client = plamo(Server(openai_reply(bad)))
    with pytest.raises(ExtractionFailed) as err:
        await ask(client)
    assert err.value.__context__ is None  # pydantic errors quote the input
    trace = "".join(traceback.format_exception(err.value))
    await ask(plamo(Server(openai_reply(json.dumps(GOOD)))))

    logged = caplog.text + "".join(str(vars(r)) for r in caplog.records)
    assert "llm_call" in logged
    for text in (logged, trace, repr(client)):
        for secret in (KEY, "SECRET-SOURCE-TEXT", "SYSTEM-INSTRUCTIONS", "MODEL-OUTPUT-TEXT"):
            assert secret not in text


# ------------------------------------------------------------------ input size


async def test_input_beyond_the_context_window_is_refused_before_sending() -> None:
    server = Server(ollama_reply(json.dumps(GOOD)))
    client = OllamaClient("qwen2.5:3b", context_window=4096, allow_training=False,
                          transport=httpx.MockTransport(server))  # fmt: skip
    with pytest.raises(InputTooLong):
        await ask(client, data="設計判断" * 2000)
    assert server.requests == []


def test_token_estimate_counts_japanese_more_heavily() -> None:
    assert estimate_tokens("設計判断") >= 4
    assert estimate_tokens("設計判断" * 100) > estimate_tokens("abcd" * 100)


# ------------------------------------------------------------------ wire formats


async def test_plamo_request() -> None:
    server = Server(openai_reply(json.dumps(GOOD)))
    await ask(plamo(server))
    request, body = server.requests[0], server.body()
    assert str(request.url) == "https://api.platform.preferredai.jp/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "plamo-3.1-prime"
    assert body["max_tokens"] == 500
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["strict"] is True
    assert body["response_format"]["json_schema"]["schema"] == strict_schema(Answer)


async def test_sakura_puts_the_schema_in_the_prompt() -> None:
    """Its API reference does not list `response_format`."""
    server = Server(openai_reply(json.dumps(GOOD)))
    client = SakuraClient(SecretStr(KEY), allow_training=False,
                          transport=httpx.MockTransport(server))  # fmt: skip
    await ask(client)
    body = server.body()
    assert str(server.requests[0].url) == "https://api.ai.sakura.ad.jp/v1/chat/completions"
    assert "response_format" not in body
    assert json.dumps(strict_schema(Answer), ensure_ascii=False) in body["messages"][0]["content"]


async def test_ollama_sets_the_context_length() -> None:
    """Its default can be 4k tokens, and a longer prompt would be cut without an error."""
    server = Server(ollama_reply(json.dumps(GOOD)))
    client = OllamaClient("qwen2.5:3b", context_window=8192, allow_training=False,
                          transport=httpx.MockTransport(server))  # fmt: skip
    result = await ask(client)
    body = server.body()
    assert str(server.requests[0].url) == "http://127.0.0.1:11434/api/chat"
    assert body["options"]["num_ctx"] == 8192
    assert body["options"]["num_predict"] == 500
    assert body["format"] == strict_schema(Answer)
    assert body["stream"] is False
    assert (result.usage.input_tokens, result.usage.output_tokens) == (100, 20)


async def test_ollama_truncation_is_detected() -> None:
    server = Server(ollama_reply('{"title": "Use', done_reason="length"))
    client = OllamaClient("qwen2.5:3b", allow_training=False,
                          transport=httpx.MockTransport(server))  # fmt: skip
    with pytest.raises(ExtractionFailed) as err:
        await ask(client)
    assert err.value.code == "output_truncated"


@pytest.mark.parametrize("model", ["gpt-oss:120b-cloud", "glm-5:cloud"])
def test_ollama_cloud_models_are_refused(model: str) -> None:
    """They run on Ollama's servers, so 'local' would be untrue."""
    with pytest.raises(ValueError, match="cloud"):
        OllamaClient(model, allow_training=False)


# ------------------------------------------------------------------ schemas


def test_strict_schema_is_flat_and_closed() -> None:
    schema = strict_schema(Answer)
    text = json.dumps(schema)
    for keyword in ("$ref", "$defs", "anyOf", '"default"', '"title": "Answer"'):
        assert keyword not in text
    assert schema["additionalProperties"] is False
    assert schema["required"] == ["title", "tags"]
    assert schema["properties"]["title"] == {"type": "string"}  # a field may be named `title`
    assert schema["properties"]["tags"]["items"]["additionalProperties"] is False


def test_strict_schema_rejects_optional_fields() -> None:
    class Loose(BaseModel):
        note: str | None

    with pytest.raises(TypeError, match="anyOf"):
        strict_schema(Loose)


# ------------------------------------------------------------------ cache


async def test_cache_avoids_a_second_call(tmp_path: Path) -> None:
    fake = FakeLLM(lambda _s, _d, _t: GOOD, allow_training=True)
    client = CachedClient(fake, tmp_path, allow_training=True)
    first, second = await ask(client), await ask(client)
    assert (first.cached, second.cached) == (False, True)
    assert second.value == first.value
    assert second.extractor_version == first.extractor_version
    assert len(fake.calls) == 1
    await ask(client, data="other text")
    assert len(fake.calls) == 2


def test_cache_refuses_an_organisation_that_does_not_allow_training(tmp_path: Path) -> None:
    fake = FakeLLM(lambda _s, _d, _t: GOOD, allow_training=False)
    with pytest.raises(DataPolicyError):
        CachedClient(fake, tmp_path, allow_training=False)


async def test_corrupt_cache_entry_is_a_miss(tmp_path: Path) -> None:
    fake = FakeLLM(lambda _s, _d, _t: GOOD, allow_training=True)
    client = CachedClient(fake, tmp_path, allow_training=True)
    await ask(client)
    entries = list(tmp_path.rglob("*.json"))  # noqa: ASYNC240
    assert len(entries) == 1
    entries[0].write_text("{", encoding="utf-8")
    assert (await ask(client)).cached is False


# ------------------------------------------------------------------ factory


def _settings(**values: Any) -> Settings:
    return Settings(_env_file=None, **values)


def test_factory_returns_nothing_by_default() -> None:
    assert build_client(_settings(llm_provider="none"), allow_training=True) is None


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ({"llm_provider": "plamo", "PLAMO_API_KEY": KEY}, PlamoClient),
        ({"llm_provider": "sakura", "SAKURA_API_KEY": KEY}, SakuraClient),
        ({"llm_provider": "ollama"}, OllamaClient),
        ({"llm_provider": "fake"}, FakeLLM),
    ],
)
def test_factory_builds_each_provider(values: dict[str, Any], expected: Callable[..., Any]) -> None:
    guarded = build_client(_settings(**values), allow_training=False)
    assert isinstance(guarded, GuardedClient)  # the circuit breaker is never left out
    client = guarded._inner
    assert type(client) is expected
    if isinstance(client, ChatClient):
        assert client.allow_training is False


@pytest.mark.parametrize("provider", ["plamo", "sakura"])
def test_factory_needs_a_key(provider: str) -> None:
    with pytest.raises(ValueError, match="API_KEY"):
        build_client(_settings(llm_provider=provider), allow_training=False)


def test_factory_caches_only_for_organisations_that_allow_training(tmp_path: Path) -> None:
    settings = _settings(llm_provider="ollama", llm_cache=True, llm_cache_dir=tmp_path)
    assert isinstance(build_client(settings, allow_training=True), CachedClient)
    uncached = build_client(settings, allow_training=False)
    assert isinstance(uncached, GuardedClient)
    assert isinstance(uncached._inner, OllamaClient)
