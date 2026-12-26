"""The demo organisation: users, synthetic documents, access lists and facts-driven extraction."""

import asyncio
import re

import pytest
import yaml
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from typer.testing import CliRunner, Result

from synapse.admin import DEMO_USERS, Role, app
from synapse.config import Settings
from synapse.db.session import tenant_session
from tests.db_helpers import reset_database


async def test_seed_and_extract(
    owner_engine: AsyncEngine, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    await reset_database(owner_engine)
    monkeypatch.setenv("SYNAPSE_LLM_PROVIDER", "fake")
    monkeypatch.setenv("SYNAPSE_DEMO_PASSWORD", "")

    async def run(*args: str) -> Result:  # the commands start their own event loop
        return await asyncio.to_thread(CliRunner().invoke, app, list(args))

    first = await run("seed-demo")
    assert first.exit_code == 0, first.output
    assert "created=60" in first.output
    assert re.search(r"password \(shown once\): \S{12,}", first.output)
    again = await run("seed-demo")
    assert "created=0 updated=0 unchanged=60" in again.output
    assert "password" not in again.output

    facts = yaml.safe_load((settings.synthetic_dir / "FACTS.yaml").read_text(encoding="utf-8"))
    planted = sum(1 for d in facts["documents"] if "decision" in d)
    extracted = await run("extract", "--repo", "synthetic/hayate-bin")
    assert "documents=60" in extracted.output
    assert f"accepted={planted} rejected_no_evidence=0 duplicates=0 failed=0" in extracted.output
    again = await run("extract", "--repo", "synthetic/hayate-bin")
    assert "unchanged=60" in again.output

    async with owner_engine.connect() as conn:
        org = (await conn.execute(text("SELECT id FROM organizations"))).scalar_one()
        users = dict((await conn.execute(text("SELECT email, id FROM users"))).all())
        edges = await conn.execute(
            text("SELECT count(*) FROM relationships WHERE relationship_type = 'SUPERSEDES'")
        )
        assert edges.scalar_one() == 7  # five chains, one of them three steps long
    visible = {}
    for role, email in DEMO_USERS.items():
        async with tenant_session(org, users[email], "app") as s:
            count = await s.execute(text("SELECT count(*) FROM source_documents"))
            visible[role] = count.scalar_one()
    assert visible == {Role.admin: 60, Role.reviewer: 57, Role.member: 55}
