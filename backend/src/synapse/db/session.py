"""Database sessions that carry the tenant context.

Every query by the API or the worker runs inside `tenant_session`. It opens a transaction
and sets `app.org_id` / `app.user_id` with `set_config(..., is_local => true)`, so both
values end with the transaction and cannot leak to the next user of a pooled connection.
Row-level security policies read them through `app_org()` and `app_user()` (ADR-0003).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from synapse.config import Settings

TenantRole = Literal["app", "worker"]

# PostgreSQL may reuse the plan of a prepared statement. Row-level security makes the size of
# the organisation part of the plan, and pooled connections serve all organisations, so a plan
# made for a small one can be a hundred times too slow in a large one. JIT compiles every policy
# again for each query, which costs more than these short queries take.
_OPTIONS = "-c plan_cache_mode=force_custom_plan -c jit=off"

_engines: dict[TenantRole, AsyncEngine] = {}

_SET_CONTEXT = text(
    "SELECT set_config('app.org_id', :org_id, true), set_config('app.user_id', :user_id, true)"
)


def get_engine(role: TenantRole, settings: Settings | None = None) -> AsyncEngine:
    """One pooled engine per database role, created on first use."""
    if role not in _engines:
        settings = settings or Settings()
        _engines[role] = create_async_engine(
            settings.database_url(role), pool_pre_ping=True, connect_args={"options": _OPTIONS}
        )
    return _engines[role]


async def dispose_engines() -> None:
    for engine in _engines.values():
        await engine.dispose()
    _engines.clear()


@asynccontextmanager
async def tenant_session(
    org_id: UUID | None,
    user_id: UUID | None,
    role: TenantRole,
    *,
    engine: AsyncEngine | None = None,
) -> AsyncIterator[AsyncSession]:
    """A session in one transaction, scoped to one organisation (and optionally one user).
    Without an organisation, a user sees only their own account and memberships.

    The transaction commits when the block exits normally and rolls back on an exception.
    Deferred constraints (e.g. "explicit needs evidence") are checked at that commit, so
    errors can be raised by the exit of this context manager.
    """
    maker = async_sessionmaker(engine or get_engine(role), expire_on_commit=False)
    async with maker() as session, session.begin():
        await session.execute(
            _SET_CONTEXT,
            {
                "org_id": str(org_id) if org_id is not None else "",
                "user_id": str(user_id) if user_id is not None else "",
            },
        )
        yield session
