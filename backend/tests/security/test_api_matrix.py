"""Every API route, called by every kind of user. A new route without a row fails.

Row: the answer to a member, a reviewer, an admin, an admin of another organisation, and
somebody who is not logged in. A resource of another organisation is 404, never 403: a 403
would confirm that it exists.
"""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.routing import iter_route_contexts
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.config import Settings
from tests.api_client import Api, running_api
from tests.security.conftest import World

V = {"row_version": 1}
ANYONE = (200, 200, 200, 200, 200)

# (method, path) -> (JSON body, statuses). {x1} and so on are ids of organisation A.
MATRIX: dict[tuple[str, str], tuple[Any, tuple[int, int, int, int, int]]] = {
    ("GET", "/healthz"): (None, ANYONE),
    ("GET", "/readyz"): (None, ANYONE),
    ("GET", "/metrics"): (None, ANYONE),  # not under /api: the web server does not forward it
    ("POST", "/api/session"): ({"email": "x@y.example", "password": "p"}, (401,) * 5),
    ("GET", "/api/session"): (None, (200, 200, 200, 200, 401)),
    ("DELETE", "/api/session"): (None, (204, 204, 204, 204, 401)),
    ("PUT", "/api/session/organization"): (
        {"organization_id": "{org_a}"}, (200, 200, 200, 404, 401)),
    ("PUT", "/api/session/locale"): ({"locale": "en"}, (204, 204, 204, 204, 401)),
    ("GET", "/api/decisions"): (None, (200, 200, 200, 200, 401)),
    ("GET", "/api/decisions/{x1}"): (None, (200, 200, 200, 404, 401)),
    ("GET", "/api/decisions/{x1}/history"): (None, (200, 200, 200, 404, 401)),
    ("POST", "/api/decisions/{x1}/approve"): (V, (403, 200, 200, 404, 401)),
    ("POST", "/api/decisions/{x1}/reject"): (V, (403, 200, 200, 404, 401)),
    ("PATCH", "/api/decisions/{x1}"): ({**V, "title": "T"}, (403, 200, 200, 404, 401)),
    ("POST", "/api/decisions/{x1}/supersessions"): (
        {**V, "replaces": "{x3}"}, (403, 200, 200, 404, 401)),
    ("DELETE", "/api/decisions/{x1}/supersessions/{x3}"): (None, (403, 204, 204, 404, 401)),
    ("GET", "/api/documents"): (None, (200, 200, 200, 200, 401)),
    ("GET", "/api/documents/{d1}"): (None, (200, 200, 200, 404, 401)),
    ("DELETE", "/api/documents/{d1}"): (None, (403, 403, 204, 404, 401)),
    ("POST", "/api/documents/{d1}/extraction"): (None, (403, 403, 202, 404, 401)),
    ("POST", "/api/ask"): ({"question": "Why PostgreSQL?"}, (200, 200, 200, 200, 401)),
    ("GET", "/api/dashboard"): (None, (200, 200, 200, 200, 401)),
    ("GET", "/api/repositories"): (None, (200, 200, 200, 200, 401)),
    ("POST", "/api/repositories/{repo_a}/imports"): (None, (403, 403, 202, 404, 401)),
    ("GET", "/api/jobs"): (None, (200, 200, 200, 200, 401)),
    ("GET", "/api/failures"): (None, (403, 403, 200, 200, 401)),
    ("POST", "/api/jobs/{job}/retry"): (None, (403, 403, 202, 404, 401)),
    ("GET", "/api/members"): (None, (403, 403, 200, 200, 401)),
    ("GET", "/api/audit"): (None, (403, 403, 200, 200, 401)),
    ("POST", "/api/webhooks/github"): ({}, (401,) * 5),  # signed, not logged in
}  # fmt: skip
PERSONAS = ("member", "reviewer", "admin", "foreign_admin", "anonymous")


@pytest.fixture(scope="module")
async def api(settings: Settings, migrated: None) -> AsyncIterator[Api]:
    async with running_api(settings) as running:
        yield running


@pytest.fixture
async def ids(world: World, owner_engine: AsyncEngine) -> dict[str, UUID]:
    """The isolation world, with one user per role, a second approved decision and a failed job."""
    extra = {"reviewer": uuid4(), "admin": uuid4(), "x3": uuid4()}
    values = {**{k: getattr(world, k) for k in World.__dataclass_fields__}, **extra}
    statements = """
      UPDATE memberships SET role = 'admin' WHERE user_id = :chika;
      INSERT INTO users (id, email, password_hash)
        VALUES (:reviewer, 'r@a.example', 'x'), (:admin, 'adm@a.example', 'x');
      INSERT INTO memberships (organization_id, user_id, role)
        VALUES (:org_a, :reviewer, 'reviewer'), (:org_a, :admin, 'admin');
      INSERT INTO graph_nodes (id, organization_id, node_type) VALUES (:x3, :org_a, 'decision');
      INSERT INTO decisions (id, organization_id, title, status, rationale_status, confidence,
        extractor_version, review_status)
        VALUES (:x3, :org_a, 'Older', 'accepted', 'unavailable', 0.5, 'test', 'approved');
      INSERT INTO decision_evidence (organization_id, decision_id, document_id, start_offset,
        end_offset, quote) VALUES (:org_a, :x3, :d1, 0, 2, 'We');
      UPDATE ingestion_jobs SET state = 'failed' WHERE organization_id = :org_a
    """
    async with owner_engine.begin() as conn:
        for sql in statements.split(";"):
            await conn.execute(text(sql), {k: v for k, v in values.items() if f":{k}" in sql})
        job = await conn.execute(
            text("SELECT id FROM ingestion_jobs WHERE organization_id = :o"), {"o": world.org_a}
        )
        values["job"] = job.scalar_one()
    return values


def fill(value: Any, ids: dict[str, UUID]) -> Any:
    if isinstance(value, str):
        return value.format(**ids) if "{" in value else value
    if isinstance(value, dict):
        return {k: fill(v, ids) for k, v in value.items()}
    return value


async def prepare(key: tuple[str, str], ids: dict[str, UUID], engine: AsyncEngine) -> None:
    """The two supersession routes need an approved x1, or a pending edge x1 -> x3."""
    async with engine.begin() as conn:
        if key[1].endswith("/supersessions"):
            await conn.execute(text("UPDATE decisions SET review_status='approved' WHERE id=:x"),
                               {"x": ids["x1"]})  # fmt: skip
        elif "/supersessions/" in key[1]:
            await conn.execute(
                text("INSERT INTO relationships (organization_id, source_node_id, target_node_id, "
                     "relationship_type, provenance) "
                     "VALUES (:o, :a, :b, 'SUPERSEDES', 'explicit')"),
                {"o": ids["org_a"], "a": ids["x1"], "b": ids["x3"]},
            )  # fmt: skip


def shape(path: str) -> str:
    """/a/{x1}/b and /a/{decision_id}/b are the same route."""
    return "/".join("{}" if part.startswith("{") else part for part in path.split("/"))


def test_every_route_has_a_row(api: Api) -> None:
    found = {
        (method, shape(route.path))
        for route in iter_route_contexts(api.app.routes)
        for method in route.methods or ()
    }
    assert found == {(m, shape(p)) for m, p in MATRIX}


@pytest.mark.parametrize("persona", PERSONAS)
@pytest.mark.parametrize("key", MATRIX, ids=lambda k: f"{k[0]} {k[1]}")
async def test_matrix(
    api: Api, ids: dict[str, UUID], owner_engine: AsyncEngine, key: tuple[str, str], persona: str
) -> None:
    body, expected = MATRIX[key]
    await prepare(key, ids, owner_engine)
    user, org = {
        "member": (ids["ana"], ids["org_a"]),
        "reviewer": (ids["reviewer"], ids["org_a"]),
        "admin": (ids["admin"], ids["org_a"]),
        "foreign_admin": (ids["chika"], ids["org_b"]),
        "anonymous": (None, None),
    }[persona]
    async with api.client(user, org) as client:
        response = await client.request(key[0], fill(key[1], ids), json=fill(body, ids))
    assert response.status_code == expected[PERSONAS.index(persona)], response.text
    if persona == "foreign_admin":
        for secret in ("PostgreSQL", "D1", "ana@a.example", str(ids["d1"])):
            if secret not in str(body):
                assert secret not in response.text
