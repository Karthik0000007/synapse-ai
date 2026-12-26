"""An API with test services, and clients that are logged in as a given user."""

import hashlib
import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from uuid import UUID

import httpx
import redis.asyncio as aioredis
from fastapi import FastAPI
from pydantic import SecretStr

from synapse.api.context import COOKIE, Services
from synapse.api.main import create_app
from synapse.config import Settings
from synapse.llm.base import LLMClient

ORIGIN = "https://synapse.test"
WEBHOOK_SECRET = "webhook-secret-for-tests"


@dataclass
class TestServices(Services):
    __test__ = False
    model: LLMClient | None = None

    def llm(self, allow_training: bool) -> LLMClient | None:
        return self.model


@dataclass
class Api:
    app: FastAPI
    services: TestServices
    sent: list[tuple[str, ...]] = field(default_factory=list)

    @asynccontextmanager
    async def client(
        self, user: UUID | None = None, org: UUID | None = None
    ) -> AsyncIterator[httpx.AsyncClient]:
        headers = {"origin": ORIGIN}
        cookies = {}
        if user is not None:
            session = await self.services.sessions.create(user, org)
            headers["x-csrf-token"] = session.csrf_token
            cookies[COOKIE] = session.token
        transport = httpx.ASGITransport(app=self.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url=ORIGIN, headers=headers, cookies=cookies
        ) as c:
            yield c


@asynccontextmanager
async def running_api(settings: Settings) -> AsyncIterator[Api]:
    settings = settings.model_copy(
        update={
            "redis_url": settings.redis_url.rsplit("/", 1)[0] + "/1",  # not the queue's database
            "public_origins": ORIGIN,
            "github_webhook_secret": SecretStr(WEBHOOK_SECRET),
            "readiness_timeout_s": 5.0,
        }
    )
    app = create_app(settings)
    original: Services = app.state.services
    redis: aioredis.Redis = original.redis
    await redis.flushdb()
    api = Api(app, TestServices(settings, redis, original.sessions, lambda *_: None))
    api.services.enqueue = lambda task, *args: api.sent.append((task, *args))
    app.state.services = api.services
    async with app.router.lifespan_context(app):
        yield api


def signed(body: bytes, delivery: str = "d-1", event: str = "push") -> dict[str, str]:
    digest = hmac.new(WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {"x-hub-signature-256": f"sha256={digest}", "x-github-delivery": delivery,
            "x-github-event": event}  # fmt: skip
