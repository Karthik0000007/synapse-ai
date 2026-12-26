"""Sakura AI Engine (Sakura Internet), processed in Japan. https://ai.sakura.ad.jp/sakura-ai/ai-engine/

The provider states that inputs are neither stored nor used for training. Its API reference
does not list `response_format`, so the schema goes into the prompt.
"""

from typing import Any, ClassVar

from pydantic import SecretStr

from synapse.llm.openai_compat import OpenAICompatibleClient


class SakuraClient(OpenAICompatibleClient):
    provider: ClassVar[str] = "sakura"
    base_url: ClassVar[str] = "https://api.ai.sakura.ad.jp/v1"
    supports_schema: ClassVar[bool] = False

    def __init__(self, api_key: SecretStr, model: str = "gpt-oss-120b", **options: Any) -> None:
        options.setdefault("context_window", 131_072)
        super().__init__(model, api_key, trains_on_input=False, **options)
