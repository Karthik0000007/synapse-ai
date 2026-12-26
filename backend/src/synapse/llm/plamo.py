"""PLaMo Prime (Preferred Networks). https://docs.plamo.preferredai.jp/en/api"""

from typing import Any, ClassVar, Literal

from pydantic import SecretStr

from synapse.llm.openai_compat import OpenAICompatibleClient

PlamoPlan = Literal["free", "standard"]


class PlamoClient(OpenAICompatibleClient):
    provider: ClassVar[str] = "plamo"
    base_url: ClassVar[str] = "https://api.platform.preferredai.jp/v1"

    def __init__(
        self,
        api_key: SecretStr,
        model: str = "plamo-3.1-prime",
        *,
        plan: PlamoPlan = "free",
        **options: Any,
    ) -> None:
        super().__init__(
            model,
            api_key,
            # The Free plan stores inputs and outputs and uses them for training.
            trains_on_input=plan == "free",
            context_window=262_144,
            **options,
        )
