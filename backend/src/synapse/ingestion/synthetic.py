"""The synthetic company in data/synthetic, as a connector.

FACTS.yaml says which documents are restricted and which demo users may read them.
"""

from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import yaml

from synapse.ingestion.connector import SourceItem
from synapse.ingestion.markdown import MarkdownConnector

SYNTHETIC_REPO = "synthetic/hayate-bin"
SYNTHETIC_PURPOSE = "架空の会社のデモデータ / Demo data of a fictional company"


def restricted_readers(root: Path) -> dict[str, list[str]]:
    """external_key → roles of the demo users on its access list."""
    facts = yaml.safe_load((root / "FACTS.yaml").read_text(encoding="utf-8"))
    return {d["key"]: d["readers"] for d in facts["documents"] if "readers" in d}


class SyntheticConnector:
    def __init__(self, root: Path) -> None:
        self._files = MarkdownConnector(root / "docs")
        self._restricted = restricted_readers(root)
        self.failures = self._files.failures

    def fetch(self, since: datetime | None) -> Iterator[SourceItem]:
        for item in self._files.fetch(since):
            hidden = item.external_key in self._restricted
            yield replace(item, visibility="restricted" if hidden else "org")
