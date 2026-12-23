"""Test connectors and the crash-test child process."""

import asyncio
import sys
import time
from collections.abc import Iterator
from datetime import UTC, datetime
from uuid import UUID

from synapse.ingestion.connector import SourceItem


def make_item(key: str, content: str, *, title: str | None = None) -> SourceItem:
    return SourceItem(
        source_type="markdown",
        external_key=key,
        url=f"https://example.test/{key}",
        title=title or key,
        content=content,
        updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        visibility="org",
    )


def numbered_items(n: int) -> list[SourceItem]:
    return [
        make_item(f"docs/{i:03}.md", f"# Doc {i}\n\nDecision {i}: we chose option {i}.\n")
        for i in range(n)
    ]


class ListConnector:
    def __init__(self, items: list[SourceItem], delay_s: float = 0.0) -> None:
        self.items = items
        self.delay_s = delay_s
        self.failures: list[str] = []

    def fetch(self, since: datetime | None) -> Iterator[SourceItem]:
        for item in self.items:
            if self.delay_s:
                time.sleep(self.delay_s)
            yield item


def crash_child(org_id: str, job_id: str, n: int, delay_s: float) -> None:
    """Runs in a separate process; the test kills it part-way through the job."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined,unused-ignore]

    from synapse.db.session import dispose_engines
    from synapse.ingestion.jobs import run_job

    async def main() -> None:
        try:
            await run_job(
                UUID(job_id),
                UUID(org_id),
                ListConnector(numbered_items(n), delay_s=delay_s),
                enqueue_extraction=lambda _doc: None,
            )
        finally:
            await dispose_engines()

    asyncio.run(main())
