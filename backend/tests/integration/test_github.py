"""GitHub connector against stored responses (PLAN.md Task 5).

`contents_*.json` are trimmed real responses from backstage/backstage (Apache-2.0).
Issue, pull request and comment fixtures are synthetic, in the REST API's shape.
"""

import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from synapse.ingestion.connector import SourceItem
from synapse.ingestion.github import GitHubConnector, RateLimitExceeded

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "github"
REPO = "backstage/backstage"
ADR_DIR = "docs/architecture-decisions"
TOKEN = "ghp_SYNAPSE_TEST_TOKEN_0123456789"
PAGE2 = "https://api.github.com/repositories/1/issues?page=2"


def load(name: str) -> Any:
    data = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    return data["items"] if isinstance(data, dict) and "items" in data else data


class FakeGitHub:
    """Routes requests to fixtures and records them."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.overrides: dict[str, Callable[[httpx.Request], httpx.Response]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path in self.overrides:
            return self.overrides[path](request)
        if path == f"/repos/{REPO}":
            return httpx.Response(200, json=load("repo.json"))
        if path == f"/repos/{REPO}/contents/{ADR_DIR}":
            return httpx.Response(200, json=load("contents_adr_dir.json"))
        if path == f"/repos/{REPO}/contents/{ADR_DIR}/adr001-add-adr-log.md":
            return httpx.Response(200, json=load("contents_adr001.json"))
        if path == f"/repos/{REPO}/contents/{ADR_DIR}/index.md":
            index = dict(load("contents_adr001.json"), path=f"{ADR_DIR}/index.md", name="index.md")
            return httpx.Response(200, json=index)
        if path == f"/repos/{REPO}/contents/{ADR_DIR}/images":
            return httpx.Response(200, json=[])
        if path == f"/repos/{REPO}/issues":
            if request.url.params.get("since"):
                return httpx.Response(200, json=load("issues_page2.json"))
            return httpx.Response(200, json=load("issues_page1.json"),
                                  headers={"Link": f'<{PAGE2}>; rel="next"'})  # fmt: skip
        if str(request.url) == PAGE2:
            return httpx.Response(200, json=load("issues_page2.json"))
        if path == f"/repos/{REPO}/issues/1/comments":
            return httpx.Response(200, json=load("comments_issue1.json"))
        if path.startswith(f"/repos/{REPO}/issues/") and path.endswith("/comments"):
            return httpx.Response(200, json=[])
        if path == f"/repos/{REPO}/pulls":
            return httpx.Response(200, json=load("pulls.json"))
        return httpx.Response(404, json={"message": "Not Found"})


class Clock:
    def __init__(self, now: float = 1_800_000_000.0) -> None:
        self.now = now
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def connector(fake: FakeGitHub, clock: Clock | None = None, **kwargs: Any) -> GitHubConnector:
    clock = clock or Clock()
    return GitHubConnector(
        REPO,
        SecretStr(TOKEN),
        [ADR_DIR],
        exclude=["adr000-template.md"],
        transport=httpx.MockTransport(fake),
        sleep=clock.sleep,
        clock=clock.time,
        **kwargs,
    )


def by_key(items: list[SourceItem]) -> dict[str, SourceItem]:
    return {i.external_key: i for i in items}


def test_files_issues_and_pulls() -> None:
    fake = FakeGitHub()
    gh = connector(fake)
    items = by_key(list(gh.fetch(None)))

    adr = items[f"{ADR_DIR}/adr001-add-adr-log.md"]
    assert adr.source_type == "adr"
    assert adr.title == "ADR001: Architecture Decision Record (ADR) log"  # from front matter
    assert "A decision was made to store ADRs" in adr.content
    assert adr.url.startswith("https://github.com/backstage/backstage/blob/")
    assert f"{ADR_DIR}/adr000-template.md" not in items  # excluded by pattern
    assert items[f"{ADR_DIR}/index.md"].source_type == "adr"

    issue = items["issue:1"]
    assert issue.source_type == "issue"
    assert "Decision: we use Redis" in issue.content  # comments are part of the thread
    assert "octocat" not in issue.content.replace("@octocat", "")  # no author lines added
    assert items["pull_request:5"].source_type == "pull_request"
    assert gh.failures == []
    assert all(r.headers["authorization"] == f"Bearer {TOKEN}" for r in fake.requests)


def test_issues_endpoint_pull_requests_are_not_issues() -> None:
    items = by_key(list(connector(FakeGitHub()).fetch(None)))
    assert "issue:2" not in items
    assert "pull_request:2" in items  # imported once, from the pulls endpoint
    assert sum(1 for k in items if k.endswith(":2")) == 1


def test_pagination_follows_link_header() -> None:
    fake = FakeGitHub()
    items = by_key(list(connector(fake).fetch(None)))
    assert "issue:4" in items  # only on page 2
    assert any(str(r.url) == PAGE2 for r in fake.requests)


def test_rate_limit_waits_until_reset() -> None:
    fake, clock = FakeGitHub(), Clock()
    reset = int(clock.now) + 30
    calls = {"n": 0}

    def limited(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(
                403,
                json={"message": "API rate limit exceeded"},
                headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(reset)},
            )
        return httpx.Response(200, json=load("repo.json"))

    fake.overrides[f"/repos/{REPO}"] = limited
    items = list(connector(fake, clock, issues=False, pulls=False).fetch(None))
    assert items
    assert clock.sleeps
    assert clock.sleeps[0] >= 30
    assert clock.now >= reset


def test_secondary_rate_limit_honours_retry_after() -> None:
    fake, clock = FakeGitHub(), Clock()
    calls = {"n": 0}

    def limited(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "7"})
        return httpx.Response(200, json=load("pulls.json"))

    fake.overrides[f"/repos/{REPO}/pulls"] = limited
    list(connector(fake, clock).fetch(None))
    assert 7 in clock.sleeps


def test_rate_limit_too_far_away_fails_the_run() -> None:
    fake, clock = FakeGitHub(), Clock()
    fake.overrides[f"/repos/{REPO}"] = lambda r: httpx.Response(
        403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(clock.now) + 7200)}
    )
    with pytest.raises(RateLimitExceeded):
        list(connector(fake, clock, max_wait_s=600).fetch(None))


def test_since_limits_a_second_run() -> None:
    fake = FakeGitHub()
    since = datetime(2026, 12, 10, tzinfo=UTC)
    items = by_key(list(connector(fake).fetch(since)))
    issue_requests = [r for r in fake.requests if r.url.path == f"/repos/{REPO}/issues"]
    assert issue_requests[0].url.params["since"] == "2026-12-10T00:00:00Z"
    keys = {k for k in items if not k.startswith(ADR_DIR)}
    assert keys == {"issue:4", "pull_request:5"}  # PR 2 was updated before `since`


def test_forbidden_or_missing_resource_is_recorded_not_fatal() -> None:
    fake = FakeGitHub()
    fake.overrides[f"/repos/{REPO}/issues/3/comments"] = lambda r: httpx.Response(404)
    fake.overrides[f"/repos/{REPO}/contents/{ADR_DIR}/index.md"] = lambda r: httpx.Response(403)
    gh = connector(fake)
    items = by_key(list(gh.fetch(None)))
    assert "issue:3" not in items  # incomplete thread is skipped, retried on the next run
    assert f"{ADR_DIR}/index.md" not in items
    assert "issue:1" in items
    assert sorted(gh.failures) == ["github_403", "github_404"]


def test_token_never_logged_or_repr(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    fake = FakeGitHub()
    gh = connector(fake)
    list(gh.fetch(None))
    assert TOKEN not in caplog.text
    assert TOKEN not in repr(gh)
    assert TOKEN not in str(gh)
    assert caplog.records, "expected some log output to check"


def test_server_errors_are_retried() -> None:
    fake, clock = FakeGitHub(), Clock()
    calls = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(502) if calls["n"] < 3 else httpx.Response(200, json=[])

    fake.overrides[f"/repos/{REPO}/pulls"] = flaky
    list(connector(fake, clock).fetch(None))
    assert calls["n"] == 3


def test_discussions_via_graphql_when_enabled() -> None:
    fake = FakeGitHub()
    page = {"data": {"repository": {"discussions": {
        "pageInfo": {"hasNextPage": False, "endCursor": None},
        "nodes": [{"number": 9, "title": "RFC: event bus", "body": "Proposal text.",
                   "url": "https://github.com/acme/widgets/discussions/9",
                   "updatedAt": "2026-12-01T00:00:00Z",
                   "comments": {"nodes": [{"body": "We chose NATS."}]}}],
    }}}}  # fmt: skip
    fake.overrides["/graphql"] = lambda r: httpx.Response(200, json=page)
    items = by_key(list(connector(fake, issues=False, pulls=False, discussions=True).fetch(None)))
    assert items["discussion:9"].source_type == "discussion"
    assert "We chose NATS." in items["discussion:9"].content
    graphql = [r for r in fake.requests if r.url.path == "/graphql"]
    assert graphql
    assert graphql[0].method == "POST"


def test_discussions_need_a_token() -> None:
    gh = GitHubConnector(REPO, None, [], issues=False, pulls=False, discussions=True,
                         transport=httpx.MockTransport(FakeGitHub()))  # fmt: skip
    assert [i for i in gh.fetch(None) if i.source_type == "discussion"] == []
    assert gh.failures == ["github_graphql_needs_token"]
