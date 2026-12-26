"""Database helpers shared by integration and security tests."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

# Every application table. TRUNCATE ... CASCADE as the owner clears the database between tests.
ALL_TABLES = (
    "organizations", "users", "memberships", "repositories", "source_documents", "document_acl",
    "document_chunks", "term_postings", "embedding_models", "embeddings", "graph_nodes",
    "decisions", "entities", "decision_statements", "decision_evidence", "relationships",
    "ingestion_jobs", "audit_logs", "extraction_runs", "decision_references",
    "document_tombstones",
)  # fmt: skip


async def reset_database(owner_engine: AsyncEngine) -> None:
    async with owner_engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {', '.join(ALL_TABLES)} RESTART IDENTITY CASCADE"))


async def tenant_tables(owner_engine: AsyncEngine) -> list[str]:
    """Every table that has an organization_id column, read from the catalogue."""
    async with owner_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'organization_id' "
                "ORDER BY table_name"
            )
        )
        return [r[0] for r in rows]
