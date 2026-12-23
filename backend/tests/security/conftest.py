"""Fixture world for the isolation tests (PLAN.md Task 2).

Organisation A has users ana and ben; organisation B has chika.
A owns public document D1 and restricted document D2 (only ben is on its ACL).
Decision X1 cites D1. Decision X2 cites D1 and D2. X2 AFFECTS entity `secret-pay`.
X1 AFFECTS entity `public-db`, so a readable entity exists too.

Data is loaded as synapse_owner (the table owner, which bypasses RLS). Every assertion
runs as synapse_app or synapse_worker through `tenant_session`.
"""

import uuid
from dataclasses import dataclass
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.db_helpers import reset_database


@dataclass(frozen=True)
class World:
    org_a: UUID
    org_b: UUID
    ana: UUID
    ben: UUID
    chika: UUID
    repo_a: UUID
    repo_b: UUID
    d1: UUID
    d2: UUID
    db1: UUID
    c1: UUID
    c2: UUID
    cb1: UUID
    x1: UUID
    x2: UUID
    s1: UUID
    s2: UUID
    e_public: UUID
    e_secret: UUID


def _ids() -> World:
    u = uuid.uuid4
    return World(*(u() for _ in range(len(World.__dataclass_fields__))))


SEED_SQL = """
INSERT INTO organizations (id, name) VALUES (:org_a, 'Org A'), (:org_b, 'Org B');
INSERT INTO users (id, email, password_hash) VALUES
  (:ana, 'ana@a.example', 'x'), (:ben, 'ben@a.example', 'x'), (:chika, 'chika@b.example', 'x');
INSERT INTO memberships (organization_id, user_id, role) VALUES
  (:org_a, :ana, 'member'), (:org_a, :ben, 'member'), (:org_b, :chika, 'member');
INSERT INTO repositories (id, organization_id, provider, external_id, processing_purpose) VALUES
  (:repo_a, :org_a, 'upload', 'a/docs', 'test'), (:repo_b, :org_b, 'upload', 'b/docs', 'test');

INSERT INTO source_documents (id, organization_id, repository_id, source_type, external_key, url,
                              title, raw_content, checksum, language, visibility) VALUES
  (:d1, :org_a, :repo_a, 'adr', 'docs/d1.md', 'https://a.example/d1', 'D1',
   'We chose PostgreSQL for the audit log.', repeat('a', 64), 'en', 'org'),
  (:d2, :org_a, :repo_a, 'markdown', 'docs/d2.md', 'https://a.example/d2', 'D2',
   'Payroll moves to secret-pay because of cost.', repeat('b', 64), 'en', 'restricted'),
  (:db1, :org_b, :repo_b, 'adr', 'docs/b1.md', 'https://b.example/b1', 'B1',
   'Org B uses Redis.', repeat('c', 64), 'en', 'org');
INSERT INTO document_acl (organization_id, document_id, user_id) VALUES (:org_a, :d2, :ben);

INSERT INTO document_chunks (id, organization_id, document_id, ordinal, start_offset, end_offset,
                             content, token_count) VALUES
  (:c1, :org_a, :d1, 0, 0, 38, 'We chose PostgreSQL for the audit log.', 6),
  (:c2, :org_a, :d2, 0, 0, 44, 'Payroll moves to secret-pay because of cost.', 6),
  (:cb1, :org_b, :db1, 0, 0, 17, 'Org B uses Redis.', 3);
INSERT INTO term_postings (organization_id, chunk_id, term, tf) VALUES
  (:org_a, :c1, 'postgresql', 1), (:org_a, :c2, 'secret-pay', 1), (:org_b, :cb1, 'redis', 1);
INSERT INTO embedding_models (id, name, revision, dimension) VALUES (1, 'test-model', 'abc', 3);
INSERT INTO embeddings (organization_id, chunk_id, model_id, embedding) VALUES
  (:org_a, :c1, 1, '[1,0,0]'), (:org_a, :c2, 1, '[0,1,0]'), (:org_b, :cb1, 1, '[0,0,1]');

INSERT INTO graph_nodes (id, organization_id, node_type) VALUES
  (:x1, :org_a, 'decision'), (:x2, :org_a, 'decision'),
  (:e_public, :org_a, 'technology'), (:e_secret, :org_a, 'service');
INSERT INTO decisions (id, organization_id, title, status, rationale_status, confidence,
                       extractor_version) VALUES
  (:x1, :org_a, 'Use PostgreSQL for audit log', 'accepted', 'explicit', 0.9, 'test'),
  (:x2, :org_a, 'Move payroll to secret-pay', 'accepted', 'explicit', 0.8, 'test');
INSERT INTO entities (id, organization_id, name, normalized_name, entity_type) VALUES
  (:e_public, :org_a, 'public-db', 'public-db', 'technology'),
  (:e_secret, :org_a, 'secret-pay', 'secret-pay', 'service');
INSERT INTO decision_statements (id, organization_id, decision_id, kind, body, provenance) VALUES
  (:s1, :org_a, :x1, 'rationale', 'Audit needs durability', 'explicit'),
  (:s2, :org_a, :x2, 'rationale', 'Cost', 'explicit');
INSERT INTO decision_evidence (organization_id, decision_id, statement_id, document_id,
                               start_offset, end_offset, quote) VALUES
  (:org_a, :x1, NULL, :d1, 0, 19, 'We chose PostgreSQL'),
  (:org_a, :x1, :s1,  :d1, 0, 38, 'We chose PostgreSQL for the audit log.'),
  (:org_a, :x2, NULL, :d1, 9, 19, 'PostgreSQL'),
  (:org_a, :x2, NULL, :d2, 0, 27, 'Payroll moves to secret-pay'),
  (:org_a, :x2, :s2,  :d2, 28, 43, 'because of cost');
INSERT INTO relationships (organization_id, source_node_id, target_node_id, relationship_type,
                           provenance) VALUES
  (:org_a, :x1, :e_public, 'AFFECTS', 'explicit'),
  (:org_a, :x2, :e_secret, 'AFFECTS', 'explicit');

INSERT INTO ingestion_jobs (organization_id, repository_id, idempotency_key) VALUES
  (:org_a, :repo_a, 'job-a'), (:org_b, :repo_b, 'job-b');
INSERT INTO audit_logs (organization_id, action, resource_type) VALUES
  (:org_a, 'seed', 'test'), (:org_b, 'seed', 'test');
"""


@pytest.fixture
async def world(owner_engine: AsyncEngine) -> World:
    w = _ids()
    params = {k: str(v) for k, v in vars(w).items()}
    await reset_database(owner_engine)
    async with owner_engine.begin() as conn:
        for statement in filter(str.strip, SEED_SQL.split(";")):
            await conn.execute(
                text(statement), {k: v for k, v in params.items() if f":{k}" in statement}
            )
    return w
