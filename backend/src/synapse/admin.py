"""`synapse-admin`: owner-role operations.

Organisations and users are created here, never through the API (PLAN.md §7). These
commands connect as synapse_owner, so they must only run on a trusted operator machine or
in the worker container.
"""

import asyncio
import sys
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated
from uuid import UUID

import typer
from argon2 import PasswordHasher
from sqlalchemy import Engine, create_engine, text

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
        repo_id = conn.execute(
            text(
                "INSERT INTO repositories (organization_id, provider, external_id, "
                "processing_purpose) VALUES (:o, :p, :x, :pur) "
                "ON CONFLICT (organization_id, provider, external_id) "
                "DO UPDATE SET processing_purpose = EXCLUDED.processing_purpose RETURNING id"
            ),
            {"o": org, "p": provider.value, "x": external_id, "pur": purpose},
        ).scalar_one()
    typer.echo(repo_id)


DEMO_ORG = "Synapse demo (public data)"


@app.command("ingest")
def ingest(
    repo: Annotated[str, typer.Option(help="owner/name, listed in data/corpus.yaml")],
    org: Annotated[
        UUID | None, typer.Option(help="Defaults to the public demo organisation")
    ] = None,
) -> None:
    """Import a corpus repository now (synchronously, as the worker role) and print counts."""
    from synapse.db.session import dispose_engines
    from synapse.ingestion.jobs import create_job, run_job
    from synapse.ingestion.sources import connector_for, load_corpus
    from synapse.worker.tasks import enqueue_extraction_for

    settings = Settings()
    entry = load_corpus(settings.corpus_file).get(repo)
    if entry is None:
        raise typer.BadParameter(
            f"{repo} is not in {settings.corpus_file.name}", param_hint="--repo"
        )

    with _owner_engine().begin() as conn:
        if org is None:
            org = conn.execute(
                text("SELECT id FROM organizations WHERE name = :n ORDER BY created_at LIMIT 1"),
                {"n": DEMO_ORG},
            ).scalar_one_or_none()
            if org is None:
                # Public data only, so LLM plans that train on inputs are allowed (PLAN.md §5).
                org = conn.execute(
                    text("INSERT INTO organizations (name, allow_training_providers) "
                         "VALUES (:n, true) RETURNING id"),
                    {"n": DEMO_ORG},
                ).scalar_one()  # fmt: skip
        repo_id = conn.execute(
            text(
                "INSERT INTO repositories (organization_id, provider, external_id, "
                "processing_purpose) VALUES (:o, 'github', :x, :p) "
                "ON CONFLICT (organization_id, provider, external_id) "
                "DO UPDATE SET processing_purpose = EXCLUDED.processing_purpose RETURNING id"
            ),
            {"o": org, "x": repo, "p": entry.purpose},
        ).scalar_one()
    org_id: UUID = org

    async def run() -> str:
        try:
            key = f"manual:{repo}:{datetime.now(UTC).isoformat()}"
            job_id = await create_job(org_id, repo_id, key)
            report = await run_job(
                job_id,
                org_id,
                connector_for("github", repo, settings),
                enqueue_extraction=enqueue_extraction_for(org_id),
            )
            return (
                f"job {job_id}: state={report.state} created={report.created} "
                f"updated={report.updated} unchanged={report.unchanged} failed={report.failed}"
                + (f" error={report.error_code}" if report.error_code else "")
            )
        finally:
            await dispose_engines()

    typer.echo(f"organisation {org_id}, repository {repo} ({entry.licence})")
    typer.echo(asyncio.run(run()))


def main() -> None:
    if sys.platform == "win32":  # psycopg async cannot use the Proactor loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # type: ignore[attr-defined,unused-ignore]
    app()
