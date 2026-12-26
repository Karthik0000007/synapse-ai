"""The OpenAI chat-completions format, spoken by PLaMo and Sakura AI Engine."""

from typing import Any, ClassVar

from pydantic import SecretStr

from synapse.llm.base import Usage
from synapse.llm.chat import ChatClient, Message, Reply, Request


class OpenAICompatibleClient(ChatClient):
    base_url: ClassVar[str]

    def __init__(self, model: str, api_key: SecretStr, **options: Any) -> None:
        super().__init__(model, **options)
        self._api_key = api_key

    def _request(self, messages: list[Message], schema: dict[str, Any], max_tokens: int) -> Request:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "max_tokens": max_tokens,  # always explicit: PLaMo's default is 20,480
            "temperature": 0,
        }
        if self.supports_schema:
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "result", "strict": True, "schema": schema},
            }
        return Request(
            url=f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self._api_key.get_secret_value()}"},
            body=body,
        )

    def _reply(self, body: Any) -> Reply:
        choice = body["choices"][0]
        usage = body.get("usage") or {}
        return Reply(
            content=choice["message"].get("content") or "",
            usage=Usage(usage.get("prompt_tokens"), usage.get("completion_tokens")),
            truncated=choice.get("finish_reason") == "length",
        )
