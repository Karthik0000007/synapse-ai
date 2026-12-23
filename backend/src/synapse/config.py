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

    # Key material for pseudonymising GitHub handles (Task 4). Per organisation keys are
    # derived from it, so it must never change once data has been imported.
    redaction_secret: SecretStr = SecretStr("")

    # GitHub fine-grained token (public repositories, read-only). Optional: without one,
    # GitHub allows 60 requests per hour. Read from GITHUB_TOKEN.
    github_token: SecretStr = Field(
        default=SecretStr(""), validation_alias=AliasChoices("GITHUB_TOKEN", "SYNAPSE_GITHUB_TOKEN")
    )
    corpus_file: Path = _REPO_ROOT / "data" / "corpus.yaml"

    readiness_timeout_s: float = 1.0
    log_level: str = "INFO"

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
