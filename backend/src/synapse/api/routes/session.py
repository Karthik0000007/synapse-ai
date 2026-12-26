"""Login, logout, organisation and language."""

import asyncio
from typing import Annotated, Literal
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, SecretStr, StringConstraints
from sqlalchemy import text

from synapse.api.context import COOKIE, LoggedIn, Services, ServicesDep, check_origin
from synapse.api.errors import ApiError
from synapse.api.limits import LOGIN_ACCOUNT, LOGIN_ACCOUNT_ADDRESS, LOGIN_ADDRESS, check
from synapse.api.sessions import ABSOLUTE_SECONDS, LoginSession
from synapse.db.session import tenant_session
from synapse.knowledge.access import Role, audit

router = APIRouter(prefix="/api/session", tags=["session"])

_hasher = PasswordHasher()
# Checked when the address is unknown, so both cases take the same time.
_NOBODY = _hasher.hash("no user has this password")

Email = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=254)]


class Login(BaseModel):
    email: Email
    password: SecretStr


class Membership(BaseModel):
    id: UUID
    name: str
    role: Role


class SessionInfo(BaseModel):
    user_id: UUID
    email: str
    locale: Literal["ja", "en"]
    organization: Membership | None
    organizations: list[Membership]
    csrf_token: str


class ChooseOrganization(BaseModel):
    organization_id: UUID


class ChooseLocale(BaseModel):
    locale: Literal["ja", "en"]


async def _memberships(user_id: UUID) -> list[Membership]:
    async with tenant_session(None, user_id, "app") as s:
        rows = await s.execute(
            text(
                "SELECT o.id, o.name, m.role FROM memberships m "
                "JOIN organizations o ON o.id = m.organization_id "
                "WHERE m.user_id = app_user() ORDER BY o.name, o.id"
            )
        )
        return [Membership(id=i, name=n, role=r) for i, n, r in rows]


async def _info(login: LoginSession) -> SessionInfo:
    async with tenant_session(None, login.user_id, "app") as s:
        user = (
            await s.execute(text("SELECT email, locale FROM users WHERE id = app_user()"))
        ).one_or_none()
    if user is None:
        raise ApiError(401, "not_logged_in")
    organizations = await _memberships(login.user_id)
    current = next((o for o in organizations if o.id == login.organization_id), None)
    return SessionInfo(user_id=login.user_id, email=user.email, locale=user.locale,
                       organization=current, organizations=organizations,
                       csrf_token=login.csrf_token)  # fmt: skip


def _verify(stored: str | None, password: SecretStr) -> bool:
    try:
        return _hasher.verify(stored or _NOBODY, password.get_secret_value()) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


async def _limit_login(svc: Services, email: str, address: str) -> None:
    await check(svc.redis, LOGIN_ADDRESS, address)
    await check(svc.redis, LOGIN_ACCOUNT_ADDRESS, email, address)
    await check(svc.redis, LOGIN_ACCOUNT, email)


@router.post("")
async def log_in(
    body: Login, request: Request, response: Response, svc: ServicesDep
) -> SessionInfo:
    check_origin(request, svc.settings)
    email = body.email.lower()
    await _limit_login(svc, email, request.client.host if request.client else "unknown")
    async with tenant_session(None, None, "app") as s:
        found = (
            await s.execute(text("SELECT id, password_hash FROM find_login(:e)"), {"e": email})
        ).one_or_none()
    stored = found.password_hash if found else None
    if not await asyncio.to_thread(_verify, stored, body.password) or found is None:
        raise ApiError(401, "wrong_email_or_password")

    organizations = await _memberships(found.id)
    first = organizations[0].id if organizations else None
    session = await svc.sessions.create(found.id, first)
    if first is not None:
        async with tenant_session(first, found.id, "app") as s:
            await audit(s, "session.started", "user", found.id)
    response.set_cookie(COOKIE, session.token, max_age=ABSOLUTE_SECONDS, path="/", httponly=True,
                        secure=True, samesite="lax")  # fmt: skip
    return await _info(session)


@router.get("")
async def current(login: LoggedIn) -> SessionInfo:
    return await _info(login)


@router.delete("", status_code=204)
async def log_out(login: LoggedIn, response: Response, svc: ServicesDep) -> None:
    await svc.sessions.delete(login)
    response.delete_cookie(COOKIE, path="/", httponly=True, secure=True, samesite="lax")


@router.put("/organization")
async def choose_organization(
    body: ChooseOrganization, login: LoggedIn, svc: ServicesDep
) -> SessionInfo:
    if body.organization_id not in {o.id for o in await _memberships(login.user_id)}:
        raise ApiError(404, "not_found")
    await svc.sessions.choose_organization(login, body.organization_id)
    changed = await svc.sessions.get(login.token)
    if changed is None:
        raise ApiError(401, "not_logged_in")
    return await _info(changed)


@router.put("/locale", status_code=204)
async def choose_locale(body: ChooseLocale, login: LoggedIn) -> None:
    async with tenant_session(None, login.user_id, "app") as s:
        await s.execute(
            text("UPDATE users SET locale = :l WHERE id = app_user()"), {"l": body.locale}
        )
