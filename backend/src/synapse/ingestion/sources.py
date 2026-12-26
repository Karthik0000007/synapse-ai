"""Which connector serves a repository. GitHub repositories must be listed in data/corpus.yaml,
with their licence, purpose and paths (only licensed public data, ADR-0004)."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from sqlalchemy import text

from synapse.config import Settings
from synapse.db.session import tenant_session
from synapse.ingestion.connector import Connector
from synapse.ingestion.github import GitHubConnector
from synapse.ingestion.synthetic import SYNTHETIC_REPO, SyntheticConnector


class UnknownRepositoryError(LookupError):
    """The repository is not in the corpus file, so its licence has not been checked."""


@dataclass(frozen=True)
class CorpusEntry:
    repo: str
    licence: str
    purpose: str
    paths: list[str]
    exclude: list[str] = field(default_factory=list)
    issues: bool = False
    pulls: bool = False
    discussions: bool = False
    labels: list[str] = field(default_factory=list)


def _entry(raw: dict[str, Any]) -> CorpusEntry:
    for key in ("repo", "licence", "purpose", "paths"):
        if not raw.get(key):
            raise ValueError(f"corpus entry {raw.get('repo', '?')!r} needs {key!r}")
    known = set(CorpusEntry.__dataclass_fields__)
    unknown = set(raw) - known
    if unknown:
        raise ValueError(f"corpus entry {raw['repo']!r} has unknown keys {sorted(unknown)}")
    return CorpusEntry(**raw)


def load_corpus(path: Path) -> dict[str, CorpusEntry]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = [_entry(raw) for raw in data.get("repositories", [])]
    return {e.repo: e for e in entries}


def connector_for(provider: str, external_id: str, settings: Settings) -> Connector:
    if provider == "upload" and external_id == SYNTHETIC_REPO:
        return SyntheticConnector(settings.synthetic_dir)
    if provider != "github":
        raise UnknownRepositoryError(external_id)
    entry = load_corpus(settings.corpus_file).get(external_id)
    if entry is None:
        raise UnknownRepositoryError(external_id)
    return GitHubConnector(
        entry.repo,
        settings.github_token,
        entry.paths,
        exclude=entry.exclude,
        issues=entry.issues,
        pulls=entry.pulls,
        discussions=entry.discussions,
        labels=entry.labels,
    )


async def connector_for_job(
    org_id: UUID, job_id: UUID, settings: Settings | None = None
) -> Connector:
    async with tenant_session(org_id, None, "worker") as s:
        provider, external_id = (
            await s.execute(
                text(
                    "SELECT r.provider, r.external_id FROM ingestion_jobs j "
                    "JOIN repositories r ON r.id = j.repository_id WHERE j.id = :j"
                ),
                {"j": job_id},
            )
        ).one()
    return connector_for(provider, external_id, settings or Settings())
