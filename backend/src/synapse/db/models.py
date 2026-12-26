"""SQLAlchemy models that mirror the schema.

The Alembic migrations are the source of truth for DDL, including constraints, triggers and
RLS policies. These classes give typed access for application code; they are never used to
create tables. `tests/security/test_models_match_schema.py` keeps the two in step.
"""

import uuid
from datetime import date, datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    SmallInteger,
    String,
    Text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {uuid.UUID: UUID(as_uuid=True), str: Text}  # noqa: RUF012


class Organization(Base):
    __tablename__ = "organizations"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str]
    retention_days: Mapped[int | None] = mapped_column(Integer)
    allow_training_providers: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class User(Base):
    """`password_hash` is deliberately not mapped: no application role can read it."""

    __tablename__ = "users"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    email: Mapped[str]
    locale: Mapped[str]


class Membership(Base):
    __tablename__ = "memberships"
    organization_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    role: Mapped[str]


class Repository(Base):
    __tablename__ = "repositories"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    provider: Mapped[str]
    external_id: Mapped[str]
    processing_purpose: Mapped[str]


class SourceDocument(Base):
    __tablename__ = "source_documents"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    repository_id: Mapped[uuid.UUID]
    source_type: Mapped[str]
    external_key: Mapped[str]
    url: Mapped[str]
    title: Mapped[str]
    raw_content: Mapped[str]
    checksum: Mapped[str] = mapped_column(String(64))
    language: Mapped[str]
    visibility: Mapped[str]
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DocumentAcl(Base):
    __tablename__ = "document_acl"
    organization_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID]
    ordinal: Mapped[int]
    heading_path: Mapped[str]
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    content: Mapped[str]
    token_count: Mapped[int]


class TermPosting(Base):
    __tablename__ = "term_postings"
    organization_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    term: Mapped[str] = mapped_column(primary_key=True)
    chunk_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    tf: Mapped[int]


class EmbeddingModel(Base):
    __tablename__ = "embedding_models"
    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    name: Mapped[str]
    revision: Mapped[str]
    dimension: Mapped[int]


class Embedding(Base):
    __tablename__ = "embeddings"
    organization_id: Mapped[uuid.UUID]
    chunk_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    model_id: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector())


class GraphNode(Base):
    __tablename__ = "graph_nodes"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    node_type: Mapped[str]


class Decision(Base):
    __tablename__ = "decisions"
    id: Mapped[uuid.UUID] = mapped_column(ForeignKey("graph_nodes.id"), primary_key=True)
    organization_id: Mapped[uuid.UUID]
    title: Mapped[str]
    chosen_option: Mapped[str | None]
    status: Mapped[str]
    rationale_status: Mapped[str]
    review_status: Mapped[str]
    confidence: Mapped[float] = mapped_column(Float)  # extraction confidence, not truth
    decision_date: Mapped[date | None] = mapped_column(Date)
    extractor_version: Mapped[str]
    row_version: Mapped[int]


class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[uuid.UUID] = mapped_column(ForeignKey("graph_nodes.id"), primary_key=True)
    organization_id: Mapped[uuid.UUID]
    name: Mapped[str]
    normalized_name: Mapped[str]
    entity_type: Mapped[str]


class DecisionStatement(Base):
    __tablename__ = "decision_statements"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    decision_id: Mapped[uuid.UUID]
    kind: Mapped[str]
    body: Mapped[str]
    provenance: Mapped[str]


class DecisionEvidence(Base):
    __tablename__ = "decision_evidence"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    decision_id: Mapped[uuid.UUID]
    statement_id: Mapped[uuid.UUID | None]
    document_id: Mapped[uuid.UUID]
    start_offset: Mapped[int]
    end_offset: Mapped[int]
    quote: Mapped[str]
    purpose: Mapped[str]


class Relationship(Base):
    __tablename__ = "relationships"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    source_node_id: Mapped[uuid.UUID]
    target_node_id: Mapped[uuid.UUID]
    relationship_type: Mapped[str]
    provenance: Mapped[str]
    review_status: Mapped[str]


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    organization_id: Mapped[uuid.UUID]
    repository_id: Mapped[uuid.UUID]
    idempotency_key: Mapped[str]
    state: Mapped[str]
    attempts: Mapped[int]
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    documents_seen: Mapped[int]
    documents_failed: Mapped[int]
    error_code: Mapped[str | None]
    # Added in migration 0002.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    documents_created: Mapped[int]
    documents_updated: Mapped[int]
    documents_unchanged: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    documents_skipped: Mapped[int]


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"
    organization_id: Mapped[uuid.UUID]
    document_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    checksum: Mapped[str] = mapped_column(String(64))
    extractor_version: Mapped[str]
    state: Mapped[str]
    accepted: Mapped[int]
    rejected_no_evidence: Mapped[int]
    duplicates: Mapped[int]
    error_code: Mapped[str | None]
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DecisionReference(Base):
    __tablename__ = "decision_references"
    organization_id: Mapped[uuid.UUID]
    decision_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    direction: Mapped[str] = mapped_column(primary_key=True)
    reference: Mapped[str] = mapped_column(primary_key=True)


class DocumentTombstone(Base):
    __tablename__ = "document_tombstones"
    organization_id: Mapped[uuid.UUID]
    repository_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    organization_id: Mapped[uuid.UUID]
    actor_id: Mapped[uuid.UUID | None]
    action: Mapped[str]
    resource_type: Mapped[str]
    resource_id: Mapped[uuid.UUID | None]
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
