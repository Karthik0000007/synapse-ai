"""FastAPI application factory."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from time import perf_counter

import redis.asyncio as aioredis
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from opentelemetry.trace import SpanKind, Status, StatusCode
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from synapse.api import errors
from synapse.api.context import Services
from synapse.api.routes import ask, decisions, documents, operations, session, webhooks
from synapse.api.sessions import SessionStore
from synapse.config import Settings
from synapse.observability.logging import configure_logging, get_logger, where
from synapse.observability.metrics import HTTP_SECONDS, registry
from synapse.observability.tracing import configure_tracing, outgoing_headers, span

log = get_logger(__name__)

_HEADERS = [
    (b"cache-control", b"no-store"),  # answers depend on who asks
    (b"x-content-type-options", b"nosniff"),
]


class Observed:
    """Time, trace and response headers. Uses the route's template, never the real URL: a
    search text or an id must not end up in metrics and traces."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        status = 500
        started_reply = False
        started = perf_counter()

        async def send_with_headers(message: Message) -> None:
            nonlocal status, started_reply
            if message["type"] == "http.response.start":
                started_reply = True
                status = message["status"]
                message["headers"] = [*message.get("headers", []), *_HEADERS]
            await send(message)

        with span("http.request", kind=SpanKind.SERVER, method=scope["method"]) as current:
            try:
                await self.app(scope, receive, send_with_headers)
            except Exception as exc:
                # Not raised again: the server would print the exception's text.
                current.set_status(Status(StatusCode.ERROR, type(exc).__name__))
                log.error(
                    "request_failed",
                    method=scope["method"],
                    route=getattr(scope.get("route"), "path", "unmatched"),
                    error=type(exc).__name__,
                    where=where(exc.__traceback__),
                )
                if started_reply:
                    raise
                reply = JSONResponse({"error": {"code": "internal_error"}}, status_code=500)
                await reply(scope, receive, send_with_headers)
            finally:
                route = getattr(scope.get("route"), "path", "unmatched")
                current.update_name(f"{scope['method']} {route}")
                current.set_attributes({"http.route": route, "http.status_code": status})
                HTTP_SECONDS.labels(scope["method"], route, str(status)).observe(
                    perf_counter() - started
                )


def send_task(task: str, *args: str) -> None:
    from synapse.worker.app import celery_app

    try:
        celery_app.send_task(task, args=list(args), headers=outgoing_headers(), retry=False)
    except Exception as exc:
        # The request itself is already stored. The scheduled jobs send lost work again.
        log.error("task_not_queued", task=task, error=type(exc).__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)
    configure_tracing(settings.otlp_endpoint, "synapse-api")
    timeout = settings.readiness_timeout_s

    engine: AsyncEngine = create_async_engine(
        settings.database_url("app"),
        pool_pre_ping=True,
        connect_args={"connect_timeout": max(1, int(settings.connection_timeout_s))},
    )
    redis_client = aioredis.from_url(
        settings.redis_url,
        socket_connect_timeout=settings.connection_timeout_s,
        socket_timeout=settings.connection_timeout_s,
    )
    services = Services(settings, redis_client, SessionStore(redis_client), send_task)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if settings.embedding_model:
            from synapse.retrieval.embedder import load_embedder

            services.embedder = await asyncio.to_thread(load_embedder, settings.embedding_model)
        yield
        await redis_client.aclose()
        await engine.dispose()

    app = FastAPI(
        title="Synapse AI",
        version="1.0.0",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,  # exported to docs/openapi.json instead
        # FastAPI's own spans contain the query string, so a search text. `Observed` replaces them.
        telemetry={
            "tracing": False,
            "metrics": False,
            "logs": False,
            "operation_spans": False,
            "auto_configure": False,
        },
    )
    app.state.settings = settings
    app.state.engine = engine
    app.state.redis = redis_client
    app.state.services = services
    app.add_middleware(Observed)
    errors.install(app)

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

    # Outside /api, so the web server never forwards these three to the internet.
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

    @app.get("/metrics", tags=["ops"], include_in_schema=False)
    async def metrics() -> Response:
        return Response(generate_latest(registry()), media_type=CONTENT_TYPE_LATEST)

    for module in (session, decisions, documents, ask, operations, webhooks):
        app.include_router(module.router)
    return app
