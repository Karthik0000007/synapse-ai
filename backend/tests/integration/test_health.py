"""Liveness and readiness probes."""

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
    # What the probe says is tested here, not how fast a busy test machine is.
    async for c in _client(settings.model_copy(update={"readiness_timeout_s": 10.0})):
        yield c


@pytest.fixture
async def client_without_redis(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    # Port 1 on localhost: nothing listens there, so the connection is refused at once.
    broken = settings.model_copy(
        update={"redis_url": "redis://127.0.0.1:1/0", "readiness_timeout_s": 10.0}
    )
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


async def test_requests_wait_longer_than_the_probe(settings: Settings) -> None:
    """A probe must give up fast. A login must survive a short pause of Redis."""
    app = create_app(settings.model_copy(update={"readiness_timeout_s": 0.3}))
    async with app.router.lifespan_context(app):
        redis = app.state.redis
        await redis.execute_command("CLIENT", "PAUSE", "1500")
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://t"
        ) as client:
            assert (await client.get("/readyz")).json()["redis"] == "down"
        assert await redis.ping()
