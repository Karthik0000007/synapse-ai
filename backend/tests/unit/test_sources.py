"""The corpus file and the connector built for a repository."""

from pathlib import Path

import pytest

from synapse.config import Settings
from synapse.ingestion.github import GitHubConnector
from synapse.ingestion.sources import UnknownRepositoryError, connector_for, load_corpus

CORPUS = Path(__file__).resolve().parents[3] / "data" / "corpus.yaml"


def test_committed_corpus_is_valid() -> None:
    corpus = load_corpus(CORPUS)
    entry = corpus["backstage/backstage"]
    assert entry.licence == "Apache-2.0"
    assert entry.paths == ["docs/architecture-decisions"]
    assert "adr000-template.md" in entry.exclude
    assert all(e.licence and e.purpose and e.paths for e in corpus.values())


def test_connector_for_github_repository(tmp_path: Path) -> None:
    settings = Settings(github_token="ghp_x", corpus_file=CORPUS)
    connector = connector_for("github", "backstage/backstage", settings)
    assert isinstance(connector, GitHubConnector)
    assert connector.paths == ["docs/architecture-decisions"]
    assert connector.issues is False


def test_repository_must_be_in_corpus() -> None:
    with pytest.raises(UnknownRepositoryError):
        connector_for("github", "someone/unlisted", Settings(corpus_file=CORPUS))


def test_corpus_entry_requires_licence(tmp_path: Path) -> None:
    bad = tmp_path / "corpus.yaml"
    bad.write_text("repositories:\n  - repo: a/b\n    purpose: x\n    paths: [docs]\n", "utf-8")
    with pytest.raises(ValueError, match="licence"):
        load_corpus(bad)
