"""Process configuration, read from SYNAPSE_* environment variables and the repository `.env`.

Inside containers, docker-compose sets the variables and points the host names at `db` and
`redis`. On the host, the same `.env` points at the ports published on 127.0.0.1.
"""

from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[3]

DbRole = Literal["owner", "app", "worker"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="SYNAPSE_",
        env_file=_REPO_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    db_host: str = "127.0.0.1"
    db_port: int = 55432
    db_name: str = "synapse"
    owner_password: SecretStr = SecretStr("")
    app_password: SecretStr = SecretStr("")
    worker_password: SecretStr = SecretStr("")

    redis_url: str = "redis://127.0.0.1:56379/0"

    # Key material for pseudonymising GitHub handles. Per organisation keys are
    # derived from it, so it must never change once data has been imported.
    redaction_secret: SecretStr = SecretStr("")

    # GitHub fine-grained token (public repositories, read-only). Optional: without one,
    # GitHub allows 60 requests per hour. Read from GITHUB_TOKEN.
    github_token: SecretStr = Field(
        default=SecretStr(""), validation_alias=AliasChoices("GITHUB_TOKEN", "SYNAPSE_GITHUB_TOKEN")
    )
    corpus_file: Path = _REPO_ROOT / "data" / "corpus.yaml"
    # Password of the demo users. Empty: `seed-demo` generates one and prints it once.
    demo_password: SecretStr = SecretStr("")
    synthetic_dir: Path = _REPO_ROOT / "data" / "synthetic"

    # LLM provider for extraction (ADR-0008). With "none", importing works and nothing is
    # extracted. An empty model means the provider's default.
    llm_provider: Literal["none", "plamo", "sakura", "ollama", "fake"] = "none"
    llm_model: str = ""
    plamo_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias=AliasChoices("PLAMO_API_KEY")
    )
    # "free" trains on inputs. Set "standard" only if the key belongs to that plan.
    plamo_plan: Literal["free", "standard"] = "free"
    sakura_api_key: SecretStr = Field(
        default=SecretStr(""), validation_alias=AliasChoices("SAKURA_API_KEY")
    )
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_context: int = 8192
    # Replies are cached only for organisations that allow training providers.
    llm_cache: bool = False
    llm_cache_dir: Path = _REPO_ROOT / ".cache" / "llm"

    # Vector search needs the `embeddings` extra. Empty: BM25 and the graph only.
    embedding_model: str = ""

    # Origins whose pages may change data, separated by commas.
    public_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    answer_timeout_s: float = 60.0
    # Shared secret of the GitHub webhook. Empty: the endpoint is off.
    github_webhook_secret: SecretStr = SecretStr("")

    otlp_endpoint: str = ""  # e.g. http://jaeger:4318. Empty: no traces.
    worker_metrics_port: int = 0  # 0: the worker serves no metrics

    readiness_timeout_s: float = 1.0  # the probe only; requests wait longer
    connection_timeout_s: float = 5.0
    log_level: str = "INFO"

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(o.strip().rstrip("/") for o in self.public_origins.split(",") if o.strip())

    def database_url(self, role: DbRole, *, driver: str = "psycopg") -> str:
        user, password = {
            "owner": ("synapse_owner", self.owner_password),
            "app": ("synapse_app", self.app_password),
            "worker": ("synapse_worker", self.worker_password),
        }[role]
        from sqlalchemy.engine import URL

        url = URL.create(
            drivername=f"postgresql+{driver}",
            username=user,
            password=password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )
        return url.render_as_string(hide_password=False)
