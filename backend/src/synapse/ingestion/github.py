"""GitHub connector: Markdown files, issues, pull requests (REST) and discussions (GraphQL).

Behaviour (PLAN.md Task 5):
- Files are listed with the contents API under each configured path; `exclude` takes
  fnmatch patterns on the file name or path. Every file is fetched on every run, and
  unchanged files are recognised by their checksum in the importer.
- The issues endpoint also returns pull requests (entries with a `pull_request` key).
  Those are skipped there and imported once, from the pulls endpoint (PLAN.md §4, item 4).
- `since` limits issues (`since=` parameter) and pull requests (sorted by update time,
  stopping at the first older one).
- Comments are appended to the body. No author names or timestamps are added (data
  minimisation); handles inside bodies are pseudonymised by the importer.
- Rate limits: on 403/429 with `x-ratelimit-remaining: 0`, wait until `x-ratelimit-reset`;
  if `retry-after` is present, wait that long. A wait longer than `max_wait_s` raises.
- A 403 or 404 on a single resource is recorded in `failures` and that resource is skipped,
  which makes the job `partial`. 5xx responses are retried with backoff.
- The token is a SecretStr. It is only ever placed in the Authorization header and never
  appears in `repr()` or in logs.
"""

import base64
import fnmatch
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx
from pydantic import SecretStr

from synapse.ingestion.connector import SourceItem
from synapse.ingestion.markdown import classify
from synapse.observability.logging import get_logger
from synapse.text.markdown import document_title

API = "https://api.github.com"
MARKDOWN_SUFFIXES = (".md", ".markdown", ".mdx")
THREAD_SEPARATOR = "\n\n---\n\n"

log = get_logger(__name__)


class GitHubError(Exception):
    """GitHub could not be read at all (repeated 5xx, network failure)."""


class RateLimitExceeded(GitHubError):
    """The rate limit resets later than we are willing to wait."""


class _Skip(Exception):
    """A single resource returned 403/404; already recorded in `failures`."""


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def _thread(body: str | None, comments: list[str]) -> str:
    return THREAD_SEPARATOR.join([body or "", *comments]).strip()


class GitHubConnector:
    def __init__(
        self,
        repo: str,
        token: SecretStr | None,
        paths: list[str],
        *,
        exclude: list[str] | None = None,
        issues: bool = True,
        pulls: bool = True,
        discussions: bool = False,
        labels: list[str] | None = None,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        max_wait_s: float = 900.0,
        max_retries: int = 3,
    ) -> None:
        self.repo = repo
        self.paths = [p.strip("/") for p in paths]
        self.exclude = exclude or []
        self.issues = issues
        self.pulls = pulls
        self.discussions = discussions
        self.labels = labels or []
        self.failures: list[str] = []
        self._token = token
        self._sleep = sleep
        self._clock = clock
        self._max_wait_s = max_wait_s
        self._max_retries = max_retries
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "synapse-ai-ingest",
        }
        secret = token.get_secret_value() if token else ""
        if secret:
            headers["Authorization"] = f"Bearer {secret}"
        self._client = httpx.Client(base_url=API, headers=headers, transport=transport, timeout=30)

    def __repr__(self) -> str:
        return f"GitHubConnector(repo={self.repo!r}, paths={self.paths!r})"

    __str__ = __repr__

    # ------------------------------------------------------------------ HTTP

    def _wait_seconds(self, response: httpx.Response) -> float | None:
        """Seconds to wait if this is a rate-limit response, else None."""
        retry_after = response.headers.get("retry-after")
        if response.status_code in (403, 429) and retry_after is not None:
            return max(1.0, float(retry_after))
        if (
            response.status_code in (403, 429)
            and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            reset = float(response.headers.get("x-ratelimit-reset", self._clock() + 60))
            return max(1.0, reset - self._clock() + 1)
        if response.status_code == 429:
            return 60.0
        return None

    def _request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        server_errors = 0
        rate_limit_waits = 0
        while True:
            try:
                response = self._client.request(method, url, **kwargs)
            except httpx.TransportError as exc:
                server_errors += 1
                if server_errors > self._max_retries:
                    raise GitHubError(type(exc).__name__) from None
                self._sleep(2.0**server_errors)
                continue

            wait = self._wait_seconds(response)
            if wait is not None:
                rate_limit_waits += 1
                if wait > self._max_wait_s or rate_limit_waits > 5:
                    raise RateLimitExceeded(f"reset in {int(wait)} s")
                log.warning("github_rate_limited", wait_s=round(wait, 1))
                self._sleep(wait)
                continue
            if response.status_code >= 500:
                server_errors += 1
                if server_errors > self._max_retries:
                    raise GitHubError(f"github_{response.status_code}")
                self._sleep(2.0**server_errors)
                continue
            if response.status_code in (403, 404):
                code = f"github_{response.status_code}"
                self.failures.append(code)
                log.warning("github_resource_unavailable", status=response.status_code)
                raise _Skip(code)
            response.raise_for_status()
            return response

    def _get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        return self._request("GET", url, params=params).json()

    def _paginate(self, url: str, params: dict[str, Any]) -> Iterator[dict[str, Any]]:
        next_url: str | None = url
        next_params: dict[str, Any] | None = params
        while next_url:
            response = self._request("GET", next_url, params=next_params)
            yield from response.json()
            next_url = response.links.get("next", {}).get("url")
            next_params = None  # the next URL already carries the query

    # ------------------------------------------------------------------ items

    def fetch(self, since: datetime | None) -> Iterator[SourceItem]:
        counts = {"files": 0, "issues": 0, "pulls": 0, "discussions": 0}
        for kind, enabled, source in (
            ("files", True, self._files),
            ("issues", self.issues, self._issues),
            ("pulls", self.pulls, self._pulls),
            ("discussions", self.discussions, self._discussions),
        ):
            if not enabled:
                continue
            try:
                for item in source(since):
                    counts[kind] += 1
                    yield item
            except _Skip:
                pass  # the whole listing was unavailable; recorded in failures
        log.info("github_fetch_done", failures=len(self.failures), **counts)

    def _excluded(self, path: str) -> bool:
        name = path.rsplit("/", 1)[-1]
        return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(path, p) for p in self.exclude)

    def _files(self, since: datetime | None) -> Iterator[SourceItem]:
        ref = self._get(f"/repos/{self.repo}")["default_branch"]
        for path in self.paths:
            yield from self._walk(path, ref)

    def _contents_url(self, path: str) -> str:
        return f"/repos/{self.repo}/contents/{quote(path)}"

    def _walk(self, path: str, ref: str) -> Iterator[SourceItem]:
        try:
            listing = self._get(self._contents_url(path), {"ref": ref})
        except _Skip:
            return
        entries = [listing] if isinstance(listing, dict) else listing
        for entry in sorted(entries, key=lambda e: e["path"]):
            if entry["type"] == "dir":
                yield from self._walk(entry["path"], ref)
            elif (
                entry["type"] == "file"
                and entry["path"].lower().endswith(MARKDOWN_SUFFIXES)
                and not self._excluded(entry["path"])
            ):
                item = self._file(entry["path"], ref)
                if item:
                    yield item

    def _file(self, path: str, ref: str) -> SourceItem | None:
        try:
            data = self._get(self._contents_url(path), {"ref": ref})
        except _Skip:
            return None
        if data.get("encoding") != "base64":  # over 1 MB: the contents API omits the body
            self.failures.append("file_too_large")
            return None
        try:
            text = base64.b64decode(data["content"]).decode("utf-8-sig")
        except UnicodeDecodeError:
            self.failures.append("not_utf8")
            return None
        name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        return SourceItem(
            source_type=classify(path),
            external_key=path,
            url=f"https://github.com/{self.repo}/blob/{ref}/{quote(path)}",
            title=document_title(text, name),
            content=text,
            updated_at=None,
        )

    def _comments(self, number: int) -> list[str]:
        url = f"/repos/{self.repo}/issues/{number}/comments"
        return [c.get("body") or "" for c in self._paginate(url, {"per_page": 100})]

    def _issues(self, since: datetime | None) -> Iterator[SourceItem]:
        params: dict[str, Any] = {"state": "all", "per_page": 100, "sort": "updated",
                                  "direction": "asc"}  # fmt: skip
        if since:
            params["since"] = _iso(since)
        if self.labels:
            params["labels"] = ",".join(self.labels)
        for issue in self._paginate(f"/repos/{self.repo}/issues", params):
            if "pull_request" in issue:
                continue  # imported from the pulls endpoint instead
            try:
                comments = self._comments(issue["number"]) if issue.get("comments") else []
            except _Skip:
                continue  # an incomplete thread is not stored; the next run retries it
            yield SourceItem(
                source_type="issue",
                external_key=f"issue:{issue['number']}",
                url=issue["html_url"],
                title=issue["title"],
                content=_thread(issue.get("body"), comments),
                updated_at=_parse(issue.get("updated_at")),
            )

    def _pulls(self, since: datetime | None) -> Iterator[SourceItem]:
        params = {"state": "all", "per_page": 100, "sort": "updated", "direction": "desc"}
        for pr in self._paginate(f"/repos/{self.repo}/pulls", params):
            updated = _parse(pr.get("updated_at"))
            if since and updated and updated < since:
                break  # sorted newest first: everything after this is older too
            try:
                comments = self._comments(pr["number"])
            except _Skip:
                continue
            yield SourceItem(
                source_type="pull_request",
                external_key=f"pull_request:{pr['number']}",
                url=pr["html_url"],
                title=pr["title"],
                content=_thread(pr.get("body"), comments),
                updated_at=updated,
            )

    _DISCUSSIONS_QUERY = """
    query($owner: String!, $name: String!, $after: String) {
      repository(owner: $owner, name: $name) {
        discussions(first: 50, after: $after, orderBy: {field: UPDATED_AT, direction: DESC}) {
          pageInfo { hasNextPage endCursor }
          nodes { number title body url updatedAt comments(first: 100) { nodes { body } } }
        }
      }
    }"""

    def _discussions(self, since: datetime | None) -> Iterator[SourceItem]:
        """Discussions exist only in the GraphQL API, which requires a token."""
        if not self._token or not self._token.get_secret_value():
            self.failures.append("github_graphql_needs_token")
            return
        owner, name = self.repo.split("/", 1)
        after: str | None = None
        while True:
            payload = {"query": self._DISCUSSIONS_QUERY,
                       "variables": {"owner": owner, "name": name, "after": after}}  # fmt: skip
            data = self._request("POST", "/graphql", json=payload).json()
            if data.get("errors"):
                self.failures.append("github_graphql_error")
                return
            page = data["data"]["repository"]["discussions"]
            for node in page["nodes"]:
                updated = _parse(node.get("updatedAt"))
                if since and updated and updated < since:
                    return
                comments = [c.get("body") or "" for c in node["comments"]["nodes"]]
                yield SourceItem(
                    source_type="discussion",
                    external_key=f"discussion:{node['number']}",
                    url=node["url"],
                    title=node["title"],
                    content=_thread(node.get("body"), comments),
                    updated_at=updated,
                )
            if not page["pageInfo"]["hasNextPage"]:
                return
            after = page["pageInfo"]["endCursor"]
