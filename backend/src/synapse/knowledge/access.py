"""Who is asking, read from the database in the same transaction as the action."""

from typing import Literal, cast

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from synapse.knowledge.errors import Forbidden

Role = Literal["member", "reviewer", "admin"]
_RANK: dict[Role, int] = {"member": 0, "reviewer": 1, "admin": 2}


async def current_role(session: AsyncSession) -> Role | None:
    role = (
        await session.execute(
            text(
                "SELECT role FROM memberships "
                "WHERE organization_id = app_org() AND user_id = app_user()"
            )
        )
    ).scalar_one_or_none()
    return cast(Role | None, role)


async def require_role(session: AsyncSession, least: Role) -> Role:
    """Never trust a role from a session cookie: it may have been taken away since."""
    role = await current_role(session)
    if role is None or _RANK[role] < _RANK[least]:
        raise Forbidden
    return role


async def audit(
    session: AsyncSession, action: str, resource_type: str, resource_id: object | None
) -> None:
    """One row per action: who, what, when. IDs only, never titles or text."""
    await session.execute(
        text(
            "INSERT INTO audit_logs (organization_id, actor_id, action, resource_type, "
            "resource_id) VALUES (app_org(), app_user(), :a, :t, :r)"
        ),
        {"a": action, "t": resource_type, "r": resource_id},
    )
