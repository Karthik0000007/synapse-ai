"""Every error is `{"error": {"code": ...}}`. The interface translates the code, so no message
is written in one language here, and no request content is echoed back."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import IntegrityError, OperationalError
from starlette.exceptions import HTTPException

from synapse.knowledge.errors import Conflict, Forbidden, Invalid, KnowledgeError, NotFound
from synapse.observability.logging import get_logger

log = get_logger(__name__)


class ApiError(Exception):
    def __init__(self, status: int, code: str, *, retry_after: int | None = None) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.retry_after = retry_after


_STATUS: dict[type[KnowledgeError], int] = {
    NotFound: 404,
    Forbidden: 403,
    Conflict: 409,
    Invalid: 422,
}


def _reply(status: int, code: str, retry_after: int | None = None) -> JSONResponse:
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return JSONResponse({"error": {"code": code}}, status_code=status, headers=headers)


def install(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _reply(exc.status, exc.code, exc.retry_after)

    @app.exception_handler(KnowledgeError)
    async def knowledge_error(_: Request, exc: KnowledgeError) -> JSONResponse:
        return _reply(_STATUS[type(exc)], exc.code)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return _reply(422, "invalid_request")

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _reply(exc.status_code, code)

    @app.exception_handler(IntegrityError)
    async def refused(_: Request, exc: IntegrityError) -> JSONResponse:
        # A database rule that the code above it did not foresee. The rule wins.
        log.warning("database_rule_refused", error=type(exc.orig).__name__)
        return _reply(409, "conflict")

    async def unavailable(_: Request, exc: Exception) -> JSONResponse:
        log.error("dependency_unavailable", error=type(exc).__name__)
        return _reply(503, "unavailable", 5)

    app.add_exception_handler(RedisError, unavailable)
    app.add_exception_handler(OperationalError, unavailable)
