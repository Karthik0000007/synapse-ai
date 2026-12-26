"""Builds the evaluation database: the synthetic company and a stored copy of Backstage's
decision records, in one organisation.

Decisions of the synthetic company come from FACTS.yaml, not from a model, and a script
approves them. So stage R4 shows what the graph adds when extraction is perfect. How good
extraction is, is measured separately (extraction.py).
"""

from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from sqlalchemy import create_engine, text

from evaluation.schema import BACKSTAGE, SYNTHETIC, checksum
from synapse.config import Settings
from synapse.db.session import tenant_session
from synapse.extraction.batch import extract_repository
from synapse.ingestion.connector import Connector
from synapse.ingestion.jobs import create_job, run_job
from synapse.ingestion.markdown import MarkdownConnector
from synapse.ingestion.synthetic import SYNTHETIC_REPO, SyntheticConnector, restricted_readers
from synapse.knowledge.decisions import get_summary, list_decisions
from synapse.knowledge.review import approve, supersede
from synapse.llm.facts import facts_script
from synapse.llm.fake import FakeLLM

ROLES = ("member", "reviewer", "admin")
PUBLIC_REPO = "backstage/backstage"
BACKEND = Path(__file__).resolve().parents[1] / "backend"


@dataclass(frozen=True, slots=True)
class World:
    org_id: UUID
    users: dict[str, UUID]  # by role
    documents: dict[UUID, str]  # id -> name as used in the questions
    repositories: dict[str, UUID]
    corpus: str  # checksum


def code_checksum() -> str:
    """Identifies the code that ran, whether or not it was committed."""
    parts = ("retrieval", "text", "ingestion", "answering", "extraction", "knowledge", "llm")
    return checksum(*(BACKEND / "src" / "synapse" / p for p in parts), pattern="**/*.py")


def corpus_checksum() -> str:
    return checksum(SYNTHETIC, BACKSTAGE)


async def build(settings: Settings) -> World:
    """Returns the organisation for the current corpus and code, and creates it the first time.
    An organisation built by older code would hide the effect of a change, so it is replaced."""
    from alembic import command
    from alembic.config import Config

    if settings.db_name != "synapse_eval":
        raise SystemExit("the evaluation only runs in the database synapse_eval")
    command.upgrade(Config(str(BACKEND / "alembic.ini")), "head")
    corpus = corpus_checksum()
    name = f"evaluation {corpus} {code_checksum()}"
    owner = create_engine(settings.database_url("owner"))
    try:
        with owner.begin() as c:
            org_id = c.execute(
                text("SELECT id FROM organizations WHERE name = :n"), {"n": name}
            ).scalar_one_or_none()
        if org_id is None:
            with owner.begin() as c:
                c.execute(text("DELETE FROM organizations WHERE name LIKE 'evaluation %'"))
            org_id = await _create(owner, settings)
            # Named last: an interrupted setup is never mistaken for a complete one.
            with owner.begin() as c:
                c.execute(text("UPDATE organizations SET name = :n WHERE id = :o"),
                          {"n": name, "o": org_id})  # fmt: skip
        with owner.begin() as c:
            users = {r: u for r, u in c.execute(
                text("SELECT role, user_id FROM memberships WHERE organization_id = :o"),
                {"o": org_id})}  # fmt: skip
            repositories = {x: i for x, i in c.execute(
                text("SELECT external_id, id FROM repositories WHERE organization_id = :o"),
                {"o": org_id})}  # fmt: skip
            documents = {i: f"{x.split('/')[0]}/{k}" for i, x, k in c.execute(
                text("SELECT d.id, r.external_id, d.external_key FROM source_documents d "
                     "JOIN repositories r ON r.id = d.repository_id WHERE r.organization_id = :o"),
                {"o": org_id})}  # fmt: skip
    finally:
        owner.dispose()
    return World(org_id, users, documents, repositories, corpus)


async def _create(owner, settings: Settings) -> UUID:  # type: ignore[no-untyped-def]
    with owner.begin() as c:
        org_id: UUID = c.execute(
            text("INSERT INTO organizations (name, allow_training_providers) "
                 "VALUES ('evaluation (incomplete)', true) RETURNING id")
        ).scalar_one()  # fmt: skip
        users = {}
        for role in ROLES:
            users[role] = c.execute(
                text("INSERT INTO users (email, password_hash) VALUES (:e, '!') "
                     "ON CONFLICT (email) DO UPDATE SET email = EXCLUDED.email RETURNING id"),
                {"e": f"{role}@evaluation.invalid"},
            ).scalar_one()  # fmt: skip
            c.execute(text("INSERT INTO memberships (organization_id, user_id, role) "
                           "VALUES (:o, :u, :r)"),
                      {"o": org_id, "u": users[role], "r": role})  # fmt: skip
        repositories = {
            repo: c.execute(
                text("INSERT INTO repositories (organization_id, provider, external_id, "
                     "processing_purpose) VALUES (:o, :p, :x, 'evaluation') RETURNING id"),
                {"o": org_id, "p": provider, "x": repo},
            ).scalar_one()
            for repo, provider in ((SYNTHETIC_REPO, "upload"), (PUBLIC_REPO, "github"))
        }  # fmt: skip

    connectors: dict[str, Connector] = {
        SYNTHETIC_REPO: SyntheticConnector(settings.synthetic_dir),
        PUBLIC_REPO: MarkdownConnector(
            BACKSTAGE, "docs/**/*.md", url_base=f"https://github.com/{PUBLIC_REPO}/blob/master"
        ),
    }
    for repo, connector in connectors.items():
        job = await create_job(org_id, repositories[repo], f"evaluation:{repo}")
        report = await run_job(job, org_id, connector, enqueue_extraction=lambda _: None)
        if report.state != "succeeded":
            raise SystemExit(f"import of {repo} ended as {report.state}")

    model = FakeLLM(facts_script(settings.synthetic_dir / "FACTS.yaml"), model="facts-fixture",
                    allow_training=True)  # fmt: skip
    await extract_repository(org_id, repositories[SYNTHETIC_REPO], client=model)
    with owner.begin() as c:
        for key, roles in restricted_readers(settings.synthetic_dir).items():
            for role in {*roles, "admin"}:
                c.execute(
                    text("INSERT INTO document_acl (organization_id, document_id, user_id) "
                         "SELECT :o, id, :u FROM source_documents "
                         "WHERE organization_id = :o AND external_key = :k"),
                    {"o": org_id, "u": users[role], "k": key},
                )  # fmt: skip
    await _approve_all(org_id, users["admin"])
    return org_id


async def _approve_all(org_id: UUID, admin: UUID) -> None:
    async with tenant_session(org_id, admin, "app") as s:
        decisions, total = await list_decisions(s, limit=500)
        if len(decisions) != total:
            raise SystemExit("more decisions than expected")
        for d in decisions:
            await approve(s, d.id, d.row_version)
        pairs = (
            await s.execute(
                text("SELECT source_node_id, target_node_id FROM relationships "
                     "WHERE relationship_type = 'SUPERSEDES' AND review_status = 'pending'")
            )
        ).all()  # fmt: skip
        for new, old in pairs:
            await supersede(s, new, old, (await get_summary(s, old)).row_version)
