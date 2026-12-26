"""Extraction bookkeeping and stricter provenance and graph rules.

- extraction_runs: the last extraction of each document, so unchanged text is not sent to a
  model twice, including documents that contain no decision.
- decision_references: "ADR-0004 replaces this" as written in the text, until it can be
  matched to a decision.
- A decision needs evidence of its own. Without any evidence, decision_readable() would let
  the whole organisation read it.
- Removing the last evidence of an explicit statement is rejected (known gap in ADR-0003).
- Approved SUPERSEDES edges cannot form a cycle. The check sees restricted decisions that the
  reviewer cannot see, so it has to live here.
- Entities without edges are removed, so no name outlives the documents it came from.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UPGRADE = """
CREATE TABLE extraction_runs (
  organization_id uuid NOT NULL,
  document_id uuid PRIMARY KEY,
  checksum char(64) NOT NULL,
  extractor_version text NOT NULL,
  state text NOT NULL CHECK (state IN ('succeeded','failed')),
  accepted int NOT NULL DEFAULT 0,
  rejected_no_evidence int NOT NULL DEFAULT 0,
  duplicates int NOT NULL DEFAULT 0,
  error_code text,                                           -- never source content
  finished_at timestamptz NOT NULL DEFAULT now(),
  FOREIGN KEY (organization_id, document_id)
    REFERENCES source_documents (organization_id, id) ON DELETE CASCADE
);
CREATE TABLE decision_references (
  organization_id uuid NOT NULL,
  decision_id uuid NOT NULL,
  direction text NOT NULL CHECK (direction IN ('supersedes','superseded_by')),
  reference text NOT NULL,
  PRIMARY KEY (decision_id, direction, reference),
  FOREIGN KEY (organization_id, decision_id)
    REFERENCES decisions (organization_id, id) ON DELETE CASCADE
);
GRANT SELECT, INSERT, UPDATE, DELETE ON extraction_runs, decision_references TO synapse_worker;
GRANT SELECT ON extraction_runs, decision_references TO synapse_app;
ALTER TABLE extraction_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE decision_references ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant ON extraction_runs USING (organization_id = app_org())
  WITH CHECK (organization_id = app_org());
CREATE POLICY tenant ON decision_references USING (organization_id = app_org())
  WITH CHECK (organization_id = app_org());
CREATE POLICY acl ON extraction_runs AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (EXISTS (SELECT 1 FROM source_documents d WHERE d.id = document_id));
CREATE POLICY acl ON decision_references AS RESTRICTIVE FOR SELECT TO synapse_app
  USING (decision_readable(decision_id, app_user()));

CREATE FUNCTION require_decision_evidence() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE d uuid;
BEGIN
  IF TG_TABLE_NAME = 'decisions' THEN
    d := NEW.id;
  ELSE
    d := OLD.decision_id;
    IF EXISTS (SELECT 1 FROM decision_statements s
               WHERE s.id = OLD.statement_id AND s.provenance = 'explicit')
       AND NOT EXISTS (SELECT 1 FROM decision_evidence e WHERE e.statement_id = OLD.statement_id)
    THEN RAISE EXCEPTION 'explicit statement % has no evidence', OLD.statement_id
         USING ERRCODE = 'check_violation', CONSTRAINT = 'explicit_needs_evidence';
    END IF;
  END IF;
  IF EXISTS (SELECT 1 FROM decisions x WHERE x.id = d)
     AND NOT EXISTS (SELECT 1 FROM decision_evidence e
                     WHERE e.decision_id = d AND e.statement_id IS NULL)
  THEN RAISE EXCEPTION 'decision % has no evidence of its own', d
       USING ERRCODE = 'check_violation', CONSTRAINT = 'decision_needs_evidence';
  END IF;
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER decision_needs_evidence AFTER INSERT ON decisions
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_decision_evidence();
CREATE CONSTRAINT TRIGGER evidence_still_sufficient AFTER UPDATE OR DELETE ON decision_evidence
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION require_decision_evidence();

-- One writer at a time per organisation for changes to the shape of the graph.
CREATE FUNCTION lock_graph(p_org uuid) RETURNS void
LANGUAGE sql VOLATILE SET search_path = public AS
$$ SELECT pg_advisory_xact_lock(hashtextextended('graph:' || p_org::text, 0)) $$;

CREATE FUNCTION reject_supersedes_cycle() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  PERFORM lock_graph(NEW.organization_id);
  IF EXISTS (
    WITH RECURSIVE older(id) AS (
      SELECT NEW.target_node_id
      UNION
      SELECT r.target_node_id FROM relationships r JOIN older o ON r.source_node_id = o.id
      WHERE r.relationship_type = 'SUPERSEDES' AND r.review_status = 'approved'
    ) SELECT 1 FROM older WHERE id = NEW.source_node_id)
  THEN RAISE EXCEPTION 'supersession would form a cycle'
       USING ERRCODE = 'check_violation', CONSTRAINT = 'supersedes_acyclic';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER supersedes_acyclic BEFORE INSERT OR UPDATE ON relationships
  FOR EACH ROW WHEN (NEW.relationship_type = 'SUPERSEDES' AND NEW.review_status = 'approved')
  EXECUTE FUNCTION reject_supersedes_cycle();

CREATE FUNCTION drop_unused_entities() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  PERFORM lock_graph(OLD.organization_id);
  DELETE FROM graph_nodes n
   WHERE n.id IN (OLD.source_node_id, OLD.target_node_id) AND n.node_type <> 'decision'
     AND NOT EXISTS (SELECT 1 FROM relationships r
                     WHERE r.source_node_id = n.id OR r.target_node_id = n.id);
  RETURN NULL;
END $$;
CREATE TRIGGER drop_unused_entities AFTER DELETE ON relationships
  FOR EACH ROW EXECUTE FUNCTION drop_unused_entities();
"""

DOWNGRADE = """
DROP TRIGGER IF EXISTS drop_unused_entities ON relationships;
DROP FUNCTION IF EXISTS drop_unused_entities();
DROP TRIGGER IF EXISTS supersedes_acyclic ON relationships;
DROP FUNCTION IF EXISTS reject_supersedes_cycle();
DROP FUNCTION IF EXISTS lock_graph(uuid);
DROP TRIGGER IF EXISTS evidence_still_sufficient ON decision_evidence;
DROP TRIGGER IF EXISTS decision_needs_evidence ON decisions;
DROP FUNCTION IF EXISTS require_decision_evidence();
DROP TABLE IF EXISTS decision_references;
DROP TABLE IF EXISTS extraction_runs;
"""


def _run(sql: str) -> None:
    # The raw cursor, without parameters: see 0001.
    dbapi_connection = op.get_bind().connection.dbapi_connection
    if dbapi_connection is None:
        raise RuntimeError("no DBAPI connection")
    with dbapi_connection.cursor() as cursor:
        cursor.execute(sql)


def upgrade() -> None:
    _run(UPGRADE)


def downgrade() -> None:
    _run(DOWNGRADE)
