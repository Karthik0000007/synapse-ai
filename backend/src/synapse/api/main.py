"""FastAPI application factory."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import redis.asyncio as aioredis
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from synapse.config import Settings
from synapse.observability.logging import configure_logging, get_logger

log = get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)
    timeout = settings.readiness_timeout_s

    engine: AsyncEngine = create_async_engine(
        settings.database_url("app"),
        pool_pre_ping=True,
        connect_args={"connect_timeout": max(1, int(timeout))},
    )
    redis_client = aioredis.from_url(
        settings.redis_url, socket_connect_timeout=timeout, socket_timeout=timeout
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        await redis_client.aclose()
        await engine.dispose()

    app = FastAPI(title="Synapse AI", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.redis = redis_client

    async def _db_ok() -> bool:
        try:
            async with asyncio.timeout(timeout):
                async with engine.connect() as conn:
                    await conn.execute(text("SELECT 1"))
            return True
        except Exception as exc:  # any failure means "not ready"
            log.warning("readiness_check_failed", dependency="db", error=type(exc).__name__)
            return False

    async def _redis_ok() -> bool:
        try:
            async with asyncio.timeout(timeout):
                await redis_client.ping()
            return True
        except Exception as exc:
            log.warning("readiness_check_failed", dependency="redis", error=type(exc).__name__)
            return False

    @app.get("/healthz", tags=["ops"])
    async def healthz() -> dict[str, str]:
        """The process is alive. Checks nothing else."""
        return {"status": "ok"}

    @app.get("/readyz", tags=["ops"])
    async def readyz() -> JSONResponse:
        """The database and Redis are reachable."""
        db, rd = await asyncio.gather(_db_ok(), _redis_ok())
        body = {"db": "ok" if db else "down", "redis": "ok" if rd else "down"}
        return JSONResponse(body, status_code=200 if db and rd else 503)

    return app
