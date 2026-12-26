"""Markdown files from a local folder."""

import re
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

from synapse.ingestion.connector import SourceItem, SourceType, Visibility
from synapse.text.markdown import document_title

_ADR_DIR = re.compile(r"(^|/)(adrs?|decisions|architecture-decisions|decision-records)(/|$)", re.I)
_ADR_FILE = re.compile(r"(^|/)adr[-_ ]?\d+[^/]*$", re.I)


_INCIDENT_DIR = re.compile(r"(^|/)(incidents?|post-?mortems?)(/|$)", re.I)


def classify(path: str) -> SourceType:
    if _INCIDENT_DIR.search(path):
        return "incident"
    return "adr" if _ADR_DIR.search(path) or _ADR_FILE.search(path) else "markdown"


class MarkdownConnector:
    """Every file matching `pattern` under `root`.

    `since` is ignored: listing files is cheap, and unchanged files are recognised by their
    checksum, so a full listing is both simpler and safer than trusting file times.
    """

    def __init__(
        self,
        root: Path,
        pattern: str = "**/*.md",
        url_base: str | None = None,
        visibility: Visibility = "org",
    ) -> None:
        self.root = root
        self.pattern = pattern
        self.url_base = url_base.rstrip("/") if url_base else None
        self.visibility: Visibility = visibility
        self.failures: list[str] = []

    def fetch(self, since: datetime | None) -> Iterator[SourceItem]:
        for path in sorted(self.root.glob(self.pattern)):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root).as_posix()
            try:
                content = path.read_bytes().decode("utf-8-sig")
            except UnicodeDecodeError:
                self.failures.append("not_utf8")
                continue
            yield SourceItem(
                source_type=classify(rel),
                external_key=rel,
                url=f"{self.url_base}/{rel}" if self.url_base else f"upload://{rel}",
                title=document_title(content, path.stem),
                content=content,
                updated_at=datetime.fromtimestamp(path.stat().st_mtime, UTC),
                visibility=self.visibility,
            )
