"""Shared fixtures. Integration and security tests need `docker compose up db redis`."""

import asyncio
import os
import sys
from collections.abc import AsyncIterator

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# psycopg's async driver cannot use the Proactor event loop that Windows uses by default.
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined,unused-ignore]

# Tests never touch the development database.
os.environ["SYNAPSE_DB_NAME"] = os.environ.get("SYNAPSE_TEST_DB_NAME", "synapse_test")
# Tests never call a real model, whatever .env says.
os.environ["SYNAPSE_LLM_PROVIDER"] = "none"

from synapse.config import Settings


@pytest.fixture(scope="session")
def settings() -> Settings:
    return Settings()


@pytest.fixture(scope="session")
def migrated(settings: Settings) -> None:
    """Rebuild the test schema from scratch once per session: downgrade to base, upgrade."""
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


@pytest.fixture(scope="session")
async def owner_engine(settings: Settings, migrated: None) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(settings.database_url("owner"))
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session", autouse=True)
async def _dispose_tenant_engines() -> AsyncIterator[None]:
    yield
    from synapse.db.session import dispose_engines

    await dispose_engines()
