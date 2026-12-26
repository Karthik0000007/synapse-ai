"""A local model through Ollama's native API.

The native API is used instead of Ollama's OpenAI-compatible one because only it accepts a
context length per request. The default can be as low as 4k tokens, and a longer prompt is cut
without an error: the model would then extract from half a document.
"""

import re
from typing import Any, ClassVar

from synapse.llm.base import Usage
from synapse.llm.chat import ChatClient, Message, Reply, Request

_CLOUD = re.compile(r"[:-]cloud$")


class OllamaClient(ChatClient):
    provider: ClassVar[str] = "ollama"

    def __init__(
        self,
        model: str = "qwen2.5:3b",
        *,
        base_url: str = "http://127.0.0.1:11434",
        context_window: int = 8192,
        **options: Any,
    ) -> None:
        if _CLOUD.search(model):
            raise ValueError(f"{model} is a cloud model: text would leave this machine")
        options.setdefault("timeout_s", 600.0)  # a laptop is slow
        super().__init__(model, trains_on_input=False, context_window=context_window, **options)
        self._base_url = base_url.rstrip("/")

    def _request(self, messages: list[Message], schema: dict[str, Any], max_tokens: int) -> Request:
        return Request(
            url=f"{self._base_url}/api/chat",
            headers={},
            body={
                "model": self.model,
                "messages": messages,
                "stream": False,
                "format": schema,
                "options": {
                    "num_ctx": self.context_window,
                    "num_predict": max_tokens,
                    "temperature": 0,
                },
            },
        )

    def _reply(self, body: Any) -> Reply:
        return Reply(
            content=body["message"].get("content") or "",
            usage=Usage(body.get("prompt_eval_count"), body.get("eval_count")),
            truncated=body.get("done_reason") == "length",
        )
