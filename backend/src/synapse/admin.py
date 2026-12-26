"""`synapse-admin`: owner-role operations.

Organisations and users are created here, never through the API. These
commands connect as synapse_owner, so they must only run on a trusted operator machine or
in the worker container.
"""

import asyncio
import secrets
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

import typer
from argon2 import PasswordHasher
from sqlalchemy import Connection, Engine, create_engine, text

from synapse.config import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False, help=__doc__)


class Role(StrEnum):
    admin = "admin"
    reviewer = "reviewer"
    member = "member"


class Provider(StrEnum):
    github = "github"
    upload = "upload"


def _owner_engine() -> Engine:
    return create_engine(Settings().database_url("owner"))


@app.command("create-org")
def create_org(
    name: Annotated[str, typer.Option(help="Display name")],
    allow_training_providers: Annotated[
        bool,
        typer.Option(help="Allow LLM plans that may train on inputs. Public/synthetic data only."),
    ] = False,
    retention_days: Annotated[int | None, typer.Option(min=1)] = None,
) -> None:
    """Create an organisation and print its id."""
    with _owner_engine().begin() as conn:
        org_id = conn.execute(
            text(
                "INSERT INTO organizations (name, allow_training_providers, retention_days) "
                "VALUES (:n, :t, :r) RETURNING id"
            ),
            {"n": name, "t": allow_training_providers, "r": retention_days},
        ).scalar_one()
    typer.echo(org_id)


@app.command("create-user")
def create_user(
    email: Annotated[str, typer.Option()],
    password: Annotated[str, typer.Option(prompt=True, hide_input=True, confirmation_prompt=True)],
    locale: Annotated[str, typer.Option()] = "ja",
) -> None:
    """Create a user (email stored in lower case, password hashed with argon2id)."""
    if len(password) < 12:
        raise typer.BadParameter("use at least 12 characters", param_hint="--password")
    if locale not in ("ja", "en"):
        raise typer.BadParameter("ja or en", param_hint="--locale")
    with _owner_engine().begin() as conn:
        user_id = conn.execute(
            text(
                "INSERT INTO users (email, password_hash, locale) VALUES (:e, :h, :l) RETURNING id"
            ),
            {"e": email.strip().lower(), "h": PasswordHasher().hash(password), "l": locale},
        ).scalar_one()
    typer.echo(user_id)


@app.command("add-member")
def add_member(
    org: Annotated[UUID, typer.Option()],
    email: Annotated[str, typer.Option()],
    role: Annotated[Role, typer.Option()],
) -> None:
    """Add a user to an organisation, or change their role there."""
    with _owner_engine().begin() as conn:
        user_id = conn.execute(
            text("SELECT id FROM users WHERE email = :e"), {"e": email.strip().lower()}
        ).scalar_one_or_none()
        if user_id is None:
            raise typer.BadParameter("no such user", param_hint="--email")
        conn.execute(
            text(
                "INSERT INTO memberships (organization_id, user_id, role) VALUES (:o, :u, :r) "
                "ON CONFLICT (organization_id, user_id) DO UPDATE SET role = EXCLUDED.role"
            ),
            {"o": org, "u": user_id, "r": role.value},
        )
    typer.echo(f"{email.strip().lower()} is {role.value} in {org}")


@app.command("add-repo")
def add_repo(
    org: Annotated[UUID, typer.Option()],
    provider: Annotated[Provider, typer.Option()],
    external_id: Annotated[str, typer.Option(help="e.g. backstage/backstage")],
    purpose: Annotated[str, typer.Option(help="Why this data is processed (purpose limitation)")],
) -> None:
    """Register a repository (idempotent) and print its id."""
    with _owner_engine().begin() as conn:
        repo_id = _repository(conn, org, provider.value, external_id, purpose)
    typer.echo(repo_id)


@app.command("delete-org")
def delete_org(
    org: Annotated[UUID, typer.Option()],
    confirm: Annotated[str, typer.Option(help="The organisation's name, to avoid mistakes")],
) -> None:
    """Delete an organisation and everything it owns, with users who belong to no other."""
    with _owner_engine().begin() as conn:
        name = conn.execute(
            text("SELECT name FROM organizations WHERE id = :o"), {"o": org}
        ).scalar_one_or_none()
        if name is None or name != confirm:
            raise typer.BadParameter("id and name do not match", param_hint="--confirm")
        members = list(
            conn.execute(
                text("SELECT user_id FROM memberships WHERE organization_id = :o"), {"o": org}
            ).scalars()
        )
        conn.execute(text("DELETE FROM audit_logs WHERE organization_id = :o"), {"o": org})
        conn.execute(text("DELETE FROM organizations WHERE id = :o"), {"o": org})
        conn.execute(
            text(
                "DELETE FROM users u WHERE u.id = ANY(:m) AND NOT EXISTS "
                "(SELECT 1 FROM memberships x WHERE x.user_id = u.id)"
            ),
            {"m": members},
        )
    settings = Settings()

    async def end_sessions() -> None:
        from redis.asyncio import Redis

        from synapse.api.sessions import SessionStore

        redis = Redis.from_url(settings.redis_url)
        for user_id in members:
            await SessionStore(redis).delete_user(user_id)
        await redis.aclose()

    from synapse.llm.cache import purge_cache

    _run_async(end_sessions)
    purge_cache(settings.llm_cache_dir)
    typer.echo(f"deleted organisation {org}")


@app.command("export-deletions")
def export_deletions() -> None:
    """Print which documents were deleted (as hashes) and which organisations exist. Keep the
    newest copy apart from the backups: a restore needs it (docs/runbook.md)."""
    with _owner_engine().connect() as conn:
        for org_id in conn.execute(text("SELECT id FROM organizations ORDER BY id")).scalars():
            typer.echo(f"organization,{org_id}")
        for row in conn.execute(
            text("SELECT organization_id, repository_id, key_hash, deleted_at "
                 "FROM document_tombstones ORDER BY deleted_at, key_hash")
        ):  # fmt: skip
            typer.echo(f"document,{row[0]},{row[1]},{row[2]},{row[3].isoformat()}")


@app.command("apply-deletions")
def apply_deletions() -> None:
    """After a restore: delete again what the exported list (standard input) says was deleted."""
    from synapse.knowledge.deletion import key_hash

    lines = [line.strip().split(",") for line in sys.stdin if line.strip()]
    known = {UUID(x[1]) for x in lines if x[0] == "organization"}
    gone = {(UUID(x[2]), x[3]): x for x in lines if x[0] == "document"}
    if not known:
        raise typer.BadParameter("standard input is not a list from export-deletions")
    deleted = 0
    with _owner_engine().begin() as conn:
        rows = conn.execute(
            text("SELECT id, organization_id, repository_id, external_key FROM source_documents")
        ).all()
        for document_id, org_id, repository_id, external_key in rows:
            if (repository_id, key_hash(repository_id, external_key)) in gone:
                conn.execute(text("DELETE FROM source_documents WHERE id = :d"),
                             {"d": document_id})  # fmt: skip
                conn.execute(
                    text("INSERT INTO audit_logs (organization_id, action, resource_type, "
                         "resource_id) VALUES (:o, 'document.deleted', 'document', :d)"),
                    {"o": org_id, "d": document_id},
                )  # fmt: skip
                deleted += 1
        for _, org, repository, digest, deleted_at in gone.values():
            conn.execute(
                text("INSERT INTO document_tombstones (organization_id, repository_id, key_hash, "
                     "deleted_at) SELECT organization_id, id, :h, :t FROM repositories "
                     "WHERE id = :r AND organization_id = :o ON CONFLICT DO NOTHING"),
                {"o": org, "r": repository, "h": digest, "t": deleted_at},
            )  # fmt: skip
        extra = [i for i in conn.execute(text("SELECT id FROM organizations ORDER BY id")).scalars()
                 if i not in known]  # fmt: skip
    typer.echo(f"documents deleted again: {deleted}")
    for org_id in extra:
        typer.echo(f"organisation {org_id} was deleted after this backup. If so, run: "
                   f"synapse-admin delete-org --org {org_id} --confirm <name>")  # fmt: skip


DEMO_ORG = "Synapse demo (public data)"
DEMO_USERS = {role: f"{role.value}@demo.synapse.example" for role in Role}


def _demo_org(conn: Connection) -> UUID:
    """The demo organisation. It holds public and synthetic data only, so LLM plans that
    train on inputs are allowed for it."""
    found: UUID | None = conn.execute(
        text("SELECT id FROM organizations WHERE name = :n ORDER BY created_at LIMIT 1"),
        {"n": DEMO_ORG},
    ).scalar_one_or_none()
    if found is not None:
        return found
    created: UUID = conn.execute(
        text(
            "INSERT INTO organizations (name, allow_training_providers) "
            "VALUES (:n, true) RETURNING id"
        ),
        {"n": DEMO_ORG},
    ).scalar_one()
    return created


def _repository(conn: Connection, org: UUID, provider: str, repo: str, purpose: str) -> UUID:
    repo_id: UUID = conn.execute(
        text(
            "INSERT INTO repositories (organization_id, provider, external_id, "
            "processing_purpose) VALUES (:o, :p, :x, :pur) "
            "ON CONFLICT (organization_id, provider, external_id) "
            "DO UPDATE SET processing_purpose = EXCLUDED.processing_purpose RETURNING id"
        ),
        {"o": org, "p": provider, "x": repo, "pur": purpose},
    ).scalar_one()
    return repo_id


def _run_async[T](body: Callable[[], Awaitable[T]]) -> T:
    from synapse.db.session import dispose_engines

    async def wrapper() -> T:
        try:
            return await body()
        finally:
            await dispose_engines()

    return asyncio.run(wrapper())


async def _import(org_id: UUID, repo_id: UUID, provider: str, repo: str, *, queue: bool) -> str:
    from synapse.ingestion.jobs import create_job, run_job
    from synapse.ingestion.sources import connector_for
    from synapse.worker.tasks import enqueue_extraction_for

    job_id = await create_job(org_id, repo_id, f"manual:{repo}:{datetime.now(UTC).isoformat()}")
    report = await run_job(
        job_id,
        org_id,
        connector_for(provider, repo, Settings()),
        enqueue_extraction=enqueue_extraction_for(org_id) if queue else lambda _document: None,
    )
    return (
        f"job {job_id}: state={report.state} created={report.created} "
        f"updated={report.updated} unchanged={report.unchanged} failed={report.failed}"
        + (f" error={report.error_code}" if report.error_code else "")
    )


@app.command("ingest")
def ingest(
    repo: Annotated[str, typer.Option(help="owner/name, listed in data/corpus.yaml")],
    org: Annotated[
        UUID | None, typer.Option(help="Defaults to the public demo organisation")
    ] = None,
) -> None:
    """Import a corpus repository now (synchronously, as the worker role) and print counts."""
    from synapse.ingestion.sources import load_corpus

    settings = Settings()
    entry = load_corpus(settings.corpus_file).get(repo)
    if entry is None:
        raise typer.BadParameter(
            f"{repo} is not in {settings.corpus_file.name}", param_hint="--repo"
        )
    with _owner_engine().begin() as conn:
        org_id = org or _demo_org(conn)
        repo_id = _repository(conn, org_id, "github", repo, entry.purpose)
    typer.echo(f"organisation {org_id}, repository {repo} ({entry.licence})")
    typer.echo(_run_async(lambda: _import(org_id, repo_id, "github", repo, queue=True)))


@app.command("extract")
def extract(
    repo: Annotated[str, typer.Option(help="a repository that has been imported")],
    org: Annotated[
        UUID | None, typer.Option(help="Defaults to the public demo organisation")
    ] = None,
) -> None:
    """Extract decisions from every document of a repository. Unchanged documents are skipped."""
    from synapse.extraction.batch import extract_repository

    with _owner_engine().begin() as conn:
        org_id = org or _demo_org(conn)
        repo_id = conn.execute(
            text("SELECT id FROM repositories WHERE organization_id = :o AND external_id = :x"),
            {"o": org_id, "x": repo},
        ).scalar_one_or_none()
    if repo_id is None:
        raise typer.BadParameter(f"{repo} has not been imported", param_hint="--repo")
    try:
        report = _run_async(lambda: extract_repository(org_id, repo_id))
    except ValueError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(2) from None
    typer.echo(" ".join(f"{k}={v}" for k, v in vars(report).items() if v is not None))


@app.command("embed")
def embed(
    org: Annotated[
        UUID | None, typer.Option(help="Defaults to the public demo organisation")
    ] = None,
) -> None:
    """Compute missing embeddings now. Imports do this by themselves."""
    from synapse.retrieval.embedder import load_embedder
    from synapse.retrieval.index import embed_missing

    name = Settings().embedding_model
    if not name:
        typer.echo("set SYNAPSE_EMBEDDING_MODEL in .env first", err=True)
        raise typer.Exit(2)
    with _owner_engine().begin() as conn:
        org_id = org or _demo_org(conn)
    typer.echo(f"embedded={_run_async(lambda: embed_missing(org_id, load_embedder(name)))}")


@app.command("reindex")
def reindex(
    org: Annotated[
        UUID | None, typer.Option(help="Defaults to the public demo organisation")
    ] = None,
) -> None:
    """Rebuild chunks and search terms after an upgrade that changes them. Then run `embed`."""
    from synapse.db.session import tenant_session
    from synapse.ingestion import importer

    with _owner_engine().begin() as conn:
        org_id = org or _demo_org(conn)

    async def body() -> int:
        async with tenant_session(org_id, None, "worker") as s:
            return await importer.reindex(s)

    typer.echo(f"documents={_run_async(body)}")


@app.command("seed-demo")
def seed_demo() -> None:
    """Create the demo users and import the synthetic company. Safe to run again."""
    from synapse.ingestion.synthetic import (
        SYNTHETIC_PURPOSE,
        SYNTHETIC_REPO,
        restricted_readers,
    )

    settings = Settings()
    given = settings.demo_password.get_secret_value()
    password = given or secrets.token_urlsafe(12)
    hashed = PasswordHasher().hash(password)
    created = False
    with _owner_engine().begin() as conn:
        org_id = _demo_org(conn)
        repo_id = _repository(conn, org_id, "upload", SYNTHETIC_REPO, SYNTHETIC_PURPOSE)
        for role, email in DEMO_USERS.items():
            new = conn.execute(
                text(
                    "INSERT INTO users (email, password_hash, locale) VALUES (:e, :h, 'ja') "
                    "ON CONFLICT (email) DO NOTHING RETURNING id"
                ),
                {"e": email, "h": hashed},
            ).scalar_one_or_none()
            created = created or new is not None
            if new is None and given:
                conn.execute(
                    text("UPDATE users SET password_hash = :h WHERE email = :e"),
                    {"e": email, "h": hashed},
                )
            conn.execute(
                text(
                    "INSERT INTO memberships (organization_id, user_id, role) "
                    "SELECT :o, id, :r FROM users WHERE email = :e "
                    "ON CONFLICT (organization_id, user_id) DO UPDATE SET role = EXCLUDED.role"
                ),
                {"o": org_id, "e": email, "r": role.value},
            )
    typer.echo(_run_async(lambda: _import(org_id, repo_id, "upload", SYNTHETIC_REPO, queue=False)))
    with _owner_engine().begin() as conn:
        for key, roles in restricted_readers(settings.synthetic_dir).items():
            conn.execute(
                text(
                    "INSERT INTO document_acl (organization_id, document_id, user_id) "
                    "SELECT :o, d.id, u.id FROM source_documents d, users u "
                    "WHERE d.repository_id = :r AND d.external_key = :k AND u.email = ANY(:e) "
                    "ON CONFLICT DO NOTHING"
                ),
                {"o": org_id, "r": repo_id, "k": key, "e": [DEMO_USERS[Role(x)] for x in roles]},
            )
    typer.echo("users: " + ", ".join(DEMO_USERS.values()))
    if created and not given:
        typer.echo(f"password (shown once): {password}")


def main() -> None:
    if sys.platform == "win32":  # psycopg async cannot use the Proactor loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined,unused-ignore]
    app()
