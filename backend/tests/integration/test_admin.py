"""`synapse-admin`: owner-role commands that create organisations, users and repositories."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from typer.testing import CliRunner

from synapse.admin import app
from tests.db_helpers import reset_database

runner = CliRunner()


def _ok(*args: str) -> str:
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result.output.strip()


async def test_create_org_user_member_repo(owner_engine: AsyncEngine) -> None:
    await reset_database(owner_engine)
    org = UUID(_ok("create-org", "--name", "Demo"))
    user = UUID(_ok("create-user", "--email", "Ana@Example.com", "--password", "pw-123456789"))
    _ok("add-member", "--org", str(org), "--email", "ana@example.com", "--role", "reviewer")
    repo = UUID(
        _ok("add-repo", "--org", str(org), "--provider", "github",
            "--external-id", "backstage/backstage", "--purpose", "demo corpus")
    )  # fmt: skip
    again = UUID(
        _ok("add-repo", "--org", str(org), "--provider", "github",
            "--external-id", "backstage/backstage", "--purpose", "demo corpus")
    )  # fmt: skip
    assert again == repo

    async with owner_engine.connect() as conn:
        email, hashed = (
            await conn.execute(
                text("SELECT email, password_hash FROM users WHERE id = :u"), {"u": user}
            )
        ).one()
        role = (
            await conn.execute(
                text("SELECT role FROM memberships WHERE organization_id = :o AND user_id = :u"),
                {"o": org, "u": user},
            )
        ).scalar_one()
        training = (
            await conn.execute(
                text("SELECT allow_training_providers FROM organizations WHERE id = :o"),
                {"o": org},
            )
        ).scalar_one()
    assert email == "ana@example.com"
    assert hashed.startswith("$argon2id$")
    assert role == "reviewer"
    assert training is False


async def test_rejects_unknown_role(owner_engine: AsyncEngine) -> None:
    await reset_database(owner_engine)
    org = _ok("create-org", "--name", "Demo")
    _ok("create-user", "--email", "ben@example.com", "--password", "pw-123456789")
    result = runner.invoke(
        app, ["add-member", "--org", org, "--email", "ben@example.com", "--role", "owner"]
    )
    assert result.exit_code != 0
