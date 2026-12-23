"""Liveness and readiness probes (PLAN.md Task 1)."""

from collections.abc import AsyncIterator

import httpx
import pytest

from synapse.api.main import create_app
from synapse.config import Settings


async def _client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client,
    ):
        yield client


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async for c in _client(settings):
        yield c


@pytest.fixture
async def client_without_redis(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    # Port 1 on localhost: nothing listens there, so the connection is refused at once.
    broken = settings.model_copy(update={"redis_url": "redis://127.0.0.1:1/0"})
    async for c in _client(broken):
        yield c


async def test_healthz_reports_alive(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_ok_when_dependencies_up(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"db": "ok", "redis": "ok"}


async def test_readyz_503_when_redis_down(client_without_redis: httpx.AsyncClient) -> None:
    response = await client_without_redis.get("/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["redis"] == "down"
    assert body["db"] == "ok"


async def test_healthz_does_not_depend_on_redis(client_without_redis: httpx.AsyncClient) -> None:
    response = await client_without_redis.get("/healthz")
    assert response.status_code == 200
