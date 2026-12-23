"""The connector contract. A connector turns a source (GitHub, a folder) into SourceItems."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, runtime_checkable

SourceType = Literal["adr", "markdown", "issue", "pull_request", "discussion", "incident"]
Visibility = Literal["org", "restricted"]


@dataclass(frozen=True, slots=True)
class SourceItem:
    source_type: SourceType
    external_key: str  # file path or "issue:123"; unique within a repository
    url: str
    title: str
    content: str  # as fetched; CRLF and personal data are handled by the importer
    updated_at: datetime | None
    visibility: Visibility = "org"


class Connector(Protocol):
    def fetch(self, since: datetime | None) -> Iterator[SourceItem]: ...


@runtime_checkable
class ReportsFailures(Protocol):
    """A connector that records resources it could not read (e.g. GitHub 403/404).

    Such failures make the job `partial`, not `failed` (PLAN.md Task 5).
    """

    failures: list[str]  # error codes only, never content
