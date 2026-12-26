"""Extracts every document of a repository, for `synapse-admin extract` and backfills."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import text

from synapse.config import Settings
from synapse.db.session import tenant_session
from synapse.extraction.pipeline import extract
from synapse.extraction.references import resolve_references
from synapse.llm.base import LLMClient, ProviderUnavailable
from synapse.llm.factory import build_client


@dataclass
class BatchReport:
    documents: int = 0
    unchanged: int = 0
    accepted: int = 0
    rejected_no_evidence: int = 0
    duplicates: int = 0
    failed: int = 0
    error_code: str | None = None


async def extract_repository(
    org_id: UUID, repo_id: UUID, *, client: LLMClient | None = None
) -> BatchReport:
    async with tenant_session(org_id, None, "worker") as s:
        documents = (
            (
                await s.execute(
                    text(
                        "SELECT id FROM source_documents WHERE repository_id = :r "
                        "ORDER BY external_key"
                    ),
                    {"r": repo_id},
                )
            )
            .scalars()
            .all()
        )
        allowed: bool = (
            await s.execute(text("SELECT allow_training_providers FROM organizations"))
        ).scalar_one()
    client = client or build_client(Settings(), allow_training=allowed)
    if client is None:
        raise ValueError("set SYNAPSE_LLM_PROVIDER in .env first")

    total = BatchReport()
    for document_id in documents:
        total.documents += 1
        try:
            report = await extract(org_id, document_id, client=client)
        except ProviderUnavailable as exc:  # one slow document must not stop the others
            total.failed += 1
            total.error_code = exc.code
            continue
        total.unchanged += report.skipped == "unchanged"
        total.accepted += report.accepted
        total.rejected_no_evidence += report.rejected_no_evidence
        total.duplicates += report.duplicates
        total.failed += report.failed
        total.error_code = report.error_code or total.error_code
    async with tenant_session(org_id, None, "worker") as s:
        await s.execute(text("SELECT lock_graph(:o)"), {"o": org_id})
        await resolve_references(s, org_id, repo_id)
    return total
