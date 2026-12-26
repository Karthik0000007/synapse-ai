"""Login sessions, kept in Redis (ADR-0011).

The browser holds a random token. Redis holds only its hash, so a copy of Redis lets nobody
log in. A session ends after 8 hours without use and in any case after 24 hours.
"""

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from uuid import UUID

from redis.asyncio import Redis

IDLE_SECONDS = 8 * 3600
ABSOLUTE_SECONDS = 24 * 3600


@dataclass(frozen=True, slots=True)
class LoginSession:
    token: str  # never stored or logged
    user_id: UUID
    organization_id: UUID | None
    csrf_token: str
    created_at: int


def _key(token: str) -> str:
    return "session:" + hashlib.sha256(token.encode()).hexdigest()


def _index(user_id: UUID) -> str:
    return f"user-sessions:{user_id}"


class SessionStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def _save(self, session: LoginSession) -> None:
        left = session.created_at + ABSOLUTE_SECONDS - int(time.time())
        key = _key(session.token)
        value = json.dumps(
            {
                "user": str(session.user_id),
                "org": str(session.organization_id) if session.organization_id else None,
                "csrf": session.csrf_token,
                "created": session.created_at,
            }
        )
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.set(key, value, ex=max(1, min(IDLE_SECONDS, left)))
            pipe.sadd(_index(session.user_id), key)
            pipe.expire(_index(session.user_id), ABSOLUTE_SECONDS)
            await pipe.execute()

    async def create(self, user_id: UUID, organization_id: UUID | None) -> LoginSession:
        """Always a new token, so a token planted before the login is worthless."""
        session = LoginSession(secrets.token_urlsafe(32), user_id, organization_id,
                               secrets.token_urlsafe(32), int(time.time()))  # fmt: skip
        await self._save(session)
        return session

    async def get(self, token: str) -> LoginSession | None:
        """Reading a session also extends it."""
        raw = await self._redis.get(_key(token))
        if raw is None:
            return None
        data = json.loads(raw)
        left = data["created"] + ABSOLUTE_SECONDS - int(time.time())
        if left <= 0:
            return None
        await self._redis.expire(_key(token), min(IDLE_SECONDS, left))
        org = UUID(data["org"]) if data["org"] else None
        return LoginSession(token, UUID(data["user"]), org, data["csrf"], data["created"])

    async def choose_organization(self, session: LoginSession, organization_id: UUID) -> None:
        await self._save(
            LoginSession(session.token, session.user_id, organization_id, session.csrf_token,
                         session.created_at)
        )  # fmt: skip

    async def delete(self, session: LoginSession) -> None:
        await self._redis.delete(_key(session.token))
        await self._redis.srem(_index(session.user_id), _key(session.token))

    async def delete_user(self, user_id: UUID) -> None:
        """End every session of a user."""
        keys = await self._redis.smembers(_index(user_id))
        await self._redis.delete(_index(user_id), *keys)
