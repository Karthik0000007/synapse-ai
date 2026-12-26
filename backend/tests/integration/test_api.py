"""Login, CSRF, limits, webhook and the paths through the API."""

import json
import logging
from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from argon2 import PasswordHasher
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.api.context import COOKIE
from synapse.api.routes import session as session_routes
from synapse.config import Settings
from synapse.llm.fake import FakeLLM
from synapse.worker.names import PURGE_LLM_CACHE, RUN_IMPORT_JOB
from tests.api_client import Api, running_api, signed
from tests.integration.test_answering import ready  # noqa: F401 (fixture)
from tests.integration.test_deletion import admins  # noqa: F401 (fixture)
from tests.integration.test_review import reviewers  # noqa: F401 (fixture)
from tests.security.conftest import World, world  # noqa: F401 (fixture)

PASSWORD = "correct horse battery"


@pytest.fixture
async def api(settings: Settings, migrated: None) -> AsyncIterator[Api]:
    async with running_api(settings) as running:
        yield running


@pytest.fixture
async def ana(world: World, owner_engine: AsyncEngine) -> UUID:
    async with owner_engine.begin() as conn:
        await conn.execute(text("UPDATE users SET password_hash = :h WHERE id = :u"),
                           {"h": PasswordHasher().hash(PASSWORD), "u": world.ana})  # fmt: skip
    return world.ana


async def test_login_and_logout(api: Api, ana: UUID, world: World) -> None:
    async with api.client() as c:
        reply = await c.post(
            "/api/session", json={"email": " ANA@a.example ", "password": PASSWORD}
        )
        assert reply.status_code == 200
        info = reply.json()
        assert (info["email"], info["locale"]) == ("ana@a.example", "ja")
        assert info["organization"] == {"id": str(world.org_a), "name": "Org A", "role": "member"}
        cookie = reply.headers["set-cookie"].lower()
        for part in ("httponly", "secure", "samesite=lax", "path=/", COOKIE.lower()):
            assert part in cookie
        assert "domain" not in cookie
        assert "password" not in reply.text

        keys = [k.decode() for k in await api.services.redis.keys("*")]
        assert not any(c.cookies[COOKIE] in k or "ana" in k for k in keys)
        c.headers["x-csrf-token"] = info["csrf_token"]
        token = c.cookies[COOKIE]
        assert (await c.delete("/api/session")).status_code == 204
        c.cookies.set(COOKIE, token)
        assert (await c.get("/api/session")).status_code == 401


async def test_wrong_password_and_unknown_address_look_the_same(
    api: Api, ana: UUID, monkeypatch: pytest.MonkeyPatch
) -> None:
    hashes: list[str] = []

    class Spy(PasswordHasher):
        def verify(self, hash: str | bytes, password: str | bytes) -> bool:
            hashes.append(str(hash))
            return super().verify(hash, password)

    monkeypatch.setattr(session_routes, "_hasher", Spy())
    replies = []
    async with api.client() as c:
        for email in ("ana@a.example", "nobody@a.example"):
            r = await c.post("/api/session", json={"email": email, "password": "wrong"})
            replies.append((r.status_code, r.text))
    assert replies[0] == replies[1] == (401, '{"error":{"code":"wrong_email_or_password"}}')
    assert len(hashes) == 2  # the slow check ran both times


async def test_login_is_limited(api: Api, ana: UUID) -> None:
    async with api.client() as c:
        body = {"email": "ana@a.example", "password": "wrong"}
        codes = [(await c.post("/api/session", json=body)).status_code for _ in range(6)]
        assert codes == [401] * 5 + [429]
        right = await c.post("/api/session", json={**body, "password": PASSWORD})
        assert right.status_code == 429  # guessing right at last does not help
        assert int(right.headers["retry-after"]) > 0


async def test_changes_need_the_token_and_the_right_origin(api: Api, reviewers: World) -> None:
    w = reviewers
    path = f"/api/decisions/{w.x1}/approve"
    async with api.client(w.ana, w.org_a) as c:
        for headers in ({"x-csrf-token": ""}, {"x-csrf-token": "guess"},
                        {"origin": "https://evil.example"}, {"origin": "null"}):  # fmt: skip
            assert (await c.post(path, json={"row_version": 1}, headers=headers)).status_code == 403
        assert (await c.post(path, json={"row_version": 1})).status_code == 200
        assert (await c.post(path, json={"row_version": 1})).status_code == 409


async def test_a_removed_member_is_out_at_once(
    api: Api, world: World, owner_engine: AsyncEngine
) -> None:
    async with api.client(world.ana, world.org_a) as c:
        assert (await c.get("/api/dashboard")).status_code == 200
        async with owner_engine.begin() as conn:
            await conn.execute(text("DELETE FROM memberships WHERE user_id = :u"), {"u": world.ana})
        assert (await c.get("/api/dashboard")).status_code == 403


async def test_cannot_choose_a_foreign_organisation(api: Api, world: World) -> None:
    async with api.client(world.ana, None) as c:
        assert (await c.get("/api/decisions")).json() == {"error": {"code": "choose_organization"}}
        foreign = {"organization_id": str(world.org_b)}
        assert (await c.put("/api/session/organization", json=foreign)).status_code == 404
        own = {"organization_id": str(world.org_a)}
        assert (await c.put("/api/session/organization", json=own)).status_code == 200
        assert (await c.get("/api/decisions")).status_code == 200


async def test_reading_is_audited(api: Api, admins: World) -> None:
    w = admins
    async with api.client(w.ben, w.org_a) as c:
        await c.get(f"/api/decisions/{w.x1}")
        await c.get(f"/api/documents/{w.d1}")
        entries = (await c.get("/api/audit")).json()["items"]
    seen = [(e["actor"], e["action"], e["resource_id"]) for e in entries[:2]]
    assert seen == [("ben@a.example", "document.read", str(w.d1)),
                    ("ben@a.example", "decision.read", str(w.x1))]  # fmt: skip


async def test_restricted_document_is_invisible(api: Api, world: World) -> None:
    async with api.client(world.ana, world.org_a) as c:
        assert (await c.get(f"/api/documents/{world.d2}")).status_code == 404
        assert (await c.get(f"/api/decisions/{world.x2}")).status_code == 404
        listing = (await c.get("/api/documents")).json()
        assert [d["title"] for d in listing["items"]] == ["D1"]
        assert listing["total"] == 1
        assert (await c.get("/api/dashboard")).json()["documents"] == 1


async def test_delete_clears_the_model_cache(api: Api, admins: World) -> None:
    async with api.client(admins.ben, admins.org_a) as c:
        assert (await c.delete(f"/api/documents/{admins.d1}")).status_code == 204
        assert (await c.get(f"/api/documents/{admins.d1}")).status_code == 404
    assert api.sent == [(PURGE_LLM_CACHE,)]


async def test_ask(api: Api, ready: World) -> None:
    api.services.model = FakeLLM(
        lambda *_: {"sufficient": True, "missing": "", "claims": [
            {"text": "For durability.", "kind": "documented", "evidence_ids": ["E2", "E99"]}]}
    )  # fmt: skip
    async with api.client(ready.ana, ready.org_a) as c:
        reply = (await c.post("/api/ask", json={"question": "Why PostgreSQL?"})).json()
        assert reply["outcome"] == "answered"
        assert reply["claims"] == [
            {"text": "For durability.", "kind": "documented", "evidence_ids": ["E2"]}
        ]
        assert reply["evidence"][1]["quote"] == "We chose PostgreSQL for the audit log."
        assert (await c.post("/api/ask", json={"question": " "})).status_code == 422


async def test_webhook(api: Api, world: World, owner_engine: AsyncEngine) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(
            text("UPDATE repositories SET provider = 'github', external_id = 'acme/Docs' "
                 "WHERE id = :r"), {"r": world.repo_a})  # fmt: skip
    body = json.dumps({"repository": {"full_name": "Acme/docs"}}).encode()
    async with api.client() as c:

        async def post(content: bytes, headers: dict[str, str]) -> tuple[int, dict[str, object]]:
            r = await c.post("/api/webhooks/github", content=content, headers=headers)
            return r.status_code, r.json()

        assert (await post(body, {}))[0] == 401
        assert (await post(body + b" ", signed(body)))[0] == 401
        assert (await post(b"[]", signed(b"[]")))[0] == 422
        assert (await post(body, signed(body, event="star"))) == (202, {"queued": 0})
        assert api.sent == []
        for _ in range(2):  # GitHub repeats a delivery
            assert await post(body, signed(body, "delivery-1")) == (202, {"queued": 1})
        other = json.dumps({"repository": {"full_name": "acme/unknown"}}).encode()
        assert await post(other, signed(other, "delivery-2")) == (202, {"queued": 0})
    assert {t[0] for t in api.sent} == {RUN_IMPORT_JOB}
    assert len(set(api.sent)) == 1  # one job
    api.services.settings = Settings().model_copy(update={"github_webhook_secret": type(
        api.services.settings.github_webhook_secret)("")})  # fmt: skip
    async with api.client() as c:
        assert (await c.post("/api/webhooks/github", content=body)).status_code == 404


async def test_errors_never_echo_the_request(api: Api, world: World) -> None:
    async with api.client(world.ana, world.org_a) as c:
        reply = await c.post("/api/ask", json={"question": 5, "secret-field": "secret-value"})
        assert (reply.status_code, reply.json()) == (422, {"error": {"code": "invalid_request"}})
        assert reply.headers["cache-control"] == "no-store"


async def test_redis_outage_is_a_503(settings: Settings, world: World) -> None:
    async with running_api(settings) as api, api.client(world.ana, world.org_a) as c:
        import redis.asyncio as aioredis

        from synapse.api.sessions import SessionStore

        down = aioredis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=1)
        api.services.sessions = SessionStore(down)
        reply = await c.get("/api/dashboard")
        assert (reply.status_code, reply.json()) == (503, {"error": {"code": "unavailable"}})


async def test_marker_never_reaches_logs_traces_or_metrics(
    api: Api, ready: World, owner_engine: AsyncEngine, caplog: pytest.LogCaptureFixture
) -> None:
    """Put a marker into a document, a title, a question, a search and a failing answer."""
    from opentelemetry import trace
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from synapse.db.session import tenant_session
    from synapse.extraction.pipeline import extract
    from synapse.ingestion.importer import import_item
    from tests.integration.fakes import make_item

    marker = "MARKER7f3a"
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    caplog.set_level(logging.DEBUG)
    documents: list[UUID] = []
    async with tenant_session(ready.org_a, None, "worker") as s:
        await import_item(s, ready.repo_a, make_item(f"{marker}.md", f"# {marker}\n\n{marker} it.",
                          title=marker), enqueue_extraction=documents.append)  # fmt: skip

    def broken(*_: object) -> dict[str, object]:
        raise ValueError(f"unexpected {marker}")

    for llm in (FakeLLM(lambda *_: {"wrong": marker}), FakeLLM(broken)):  # type: ignore[arg-type]
        api.services.model = llm
        async with api.client(ready.ana, ready.org_a) as c:
            found = await c.get("/api/documents", params={"q": marker})
            assert found.json()["total"] == 1
            await c.get(f"/api/decisions?q={marker}")
            await c.post("/api/ask", json={"question": f"What about {marker}?"})
            await c.post("/api/session", json={"email": f"{marker}@x.example", "password": marker})
            metrics = (await c.get("/metrics")).text
    await extract(ready.org_a, documents[0], client=FakeLLM(lambda *_: {"decisions": marker}))
    spans = exporter.get_finished_spans()
    assert {"answer", "POST /api/ask"} <= {s.name for s in spans}
    assert "synapse_answers_total" in metrics
    ours = [r for r in caplog.records if not r.name.startswith(("httpx", "asyncio"))]
    assert ours
    for output in (*(str(vars(r)) + r.getMessage() for r in ours), *(s.to_json() for s in spans),
                   metrics):  # fmt: skip
        assert marker.lower() not in output.lower()
