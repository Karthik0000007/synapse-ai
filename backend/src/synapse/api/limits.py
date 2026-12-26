"""Rate limits: a counter per time window in Redis. Keys hold hashes, not e-mail addresses."""

import hashlib
import time
from dataclasses import dataclass

from redis.asyncio import Redis

from synapse.api.errors import ApiError


@dataclass(frozen=True, slots=True)
class Limit:
    name: str
    requests: int
    seconds: int


LOGIN_ACCOUNT_ADDRESS = Limit("login-pair", 5, 900)
LOGIN_ADDRESS = Limit("login-address", 30, 900)
LOGIN_ACCOUNT = Limit("login-account", 50, 900)
ORGANIZATION = Limit("org", 1200, 60)
ASK = Limit("ask", 30, 60)
WEBHOOK = Limit("webhook", 120, 60)


async def check(redis: Redis, limit: Limit, *who: object) -> None:
    """Count this request. Raise 429 when the window is full."""
    now = int(time.time())
    window = now // limit.seconds
    digest = hashlib.sha256("|".join(map(str, who)).encode()).hexdigest()[:32]
    key = f"limit:{limit.name}:{digest}:{window}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(key)
        pipe.expire(key, limit.seconds)
        count, _ = await pipe.execute()
    if count > limit.requests:
        raise ApiError(429, "too_many_requests",
                       retry_after=(window + 1) * limit.seconds - now)  # fmt: skip
