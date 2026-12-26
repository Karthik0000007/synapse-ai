"""Who is calling. Every protected route depends on `member`, `reviewer` or `admin`."""

import secrets
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Annotated, Protocol
from uuid import UUID

from fastapi import Depends, Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.api.errors import ApiError
from synapse.api.limits import ORGANIZATION, check
from synapse.api.sessions import LoginSession, SessionStore
from synapse.config import Settings
from synapse.db.session import tenant_session
from synapse.knowledge.access import Role, current_role, require_role
from synapse.llm.base import LLMClient
from synapse.retrieval.types import Embedder

COOKIE = "__Host-synapse"  # the prefix makes browsers insist on Secure and Path=/
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


class Enqueue(Protocol):
    def __call__(self, task: str, *args: str) -> None: ...


@dataclass(slots=True)
class Services:
    """What the routes need, replaceable in tests."""

    settings: Settings
    redis: Redis
    sessions: SessionStore
    enqueue: Enqueue
    embedder: Embedder | None = None

    def llm(self, allow_training: bool) -> LLMClient | None:
        from synapse.llm.factory import build_client

        return build_client(self.settings, allow_training=allow_training)


def services(request: Request) -> Services:
    found: Services = request.app.state.services
    return found


ServicesDep = Annotated[Services, Depends(services)]


def check_origin(request: Request, settings: Settings) -> None:
    """Browsers send Origin with every state-changing request. Scripts may leave it out; they
    still need the CSRF token."""
    origin = request.headers.get("origin")
    if origin is not None and origin not in settings.allowed_origins:
        raise ApiError(403, "bad_origin")


async def logged_in(request: Request, svc: ServicesDep) -> LoginSession:
    token = request.cookies.get(COOKIE)
    session = await svc.sessions.get(token) if token else None
    if session is None:
        raise ApiError(401, "not_logged_in")
    if request.method not in SAFE_METHODS:
        check_origin(request, svc.settings)
        given = request.headers.get("x-csrf-token", "")
        if not secrets.compare_digest(given.encode(), session.csrf_token.encode()):
            raise ApiError(403, "bad_csrf_token")
    return session


LoggedIn = Annotated[LoginSession, Depends(logged_in)]


@dataclass(frozen=True, slots=True)
class Caller:
    user_id: UUID
    org_id: UUID
    role: Role

    def session(self) -> AbstractAsyncContextManager[AsyncSession]:
        """One transaction, in which row-level security sees this user. It is committed
        before the response is sent, so a "200" is never followed by a failed commit."""
        return tenant_session(self.org_id, self.user_id, "app")


async def member(login: LoggedIn, svc: ServicesDep) -> Caller:
    if login.organization_id is None:
        raise ApiError(409, "choose_organization")
    async with tenant_session(login.organization_id, login.user_id, "app") as s:
        role = await current_role(s)  # from the database: it may have been taken away
    if role is None:
        raise ApiError(403, "not_a_member")
    await check(svc.redis, ORGANIZATION, login.organization_id)
    return Caller(login.user_id, login.organization_id, role)


Member = Annotated[Caller, Depends(member)]


async def reviewer(caller: Member) -> Caller:
    async with caller.session() as s:
        await require_role(s, "reviewer")
    return caller


async def admin(caller: Member) -> Caller:
    async with caller.session() as s:
        await require_role(s, "admin")
    return caller


Reviewer = Annotated[Caller, Depends(reviewer)]
Admin = Annotated[Caller, Depends(admin)]
