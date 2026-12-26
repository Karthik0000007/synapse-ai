"""Builds the configured LLM client for one organisation."""

from pydantic import SecretStr

from synapse.config import Settings
from synapse.llm.base import LLMClient
from synapse.llm.breaker import GuardedClient
from synapse.llm.cache import CachedClient
from synapse.llm.facts import facts_script
from synapse.llm.fake import FakeLLM
from synapse.llm.ollama import OllamaClient
from synapse.llm.plamo import PlamoClient
from synapse.llm.sakura import SakuraClient


def _key(value: SecretStr, name: str) -> SecretStr:
    if not value.get_secret_value():
        raise ValueError(f"set {name} in .env to use this provider")
    return value


def build_client(settings: Settings, *, allow_training: bool) -> LLMClient | None:
    """`allow_training` is the organisation's `allow_training_providers` flag.

    Returns None when no provider is configured: importing works without an LLM.
    """
    model = {"model": settings.llm_model} if settings.llm_model else {}
    client: PlamoClient | SakuraClient | OllamaClient | FakeLLM
    match settings.llm_provider:
        case "none":
            return None
        case "plamo":
            client = PlamoClient(
                _key(settings.plamo_api_key, "PLAMO_API_KEY"),
                plan=settings.plamo_plan,
                allow_training=allow_training,
                **model,
            )
        case "sakura":
            client = SakuraClient(
                _key(settings.sakura_api_key, "SAKURA_API_KEY"),
                allow_training=allow_training,
                **model,
            )
        case "ollama":
            client = OllamaClient(
                base_url=settings.ollama_url,
                context_window=settings.ollama_context,
                allow_training=allow_training,
                **model,
            )
        case "fake":
            client = FakeLLM(
                facts_script(settings.synthetic_dir / "FACTS.yaml"),
                model="facts-fixture",
                allow_training=allow_training,
            )
    guarded = GuardedClient(client, settings.llm_provider)
    if settings.llm_cache and allow_training:
        return CachedClient(guarded, settings.llm_cache_dir, allow_training=True)
    return guarded
