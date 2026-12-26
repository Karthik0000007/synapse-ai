"""Why a passage belongs to a decision.

`decision`: the passage states the decision. `reference`: it only says that the decision
replaces another one. Without the difference, "This decision replaces ADR-0001" was quoted as
the proof of what had been decided. A reference alone does not prove a decision.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-26
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_RULE = """
CREATE OR REPLACE FUNCTION require_decision_evidence() RETURNS trigger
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
                     WHERE e.decision_id = d AND e.statement_id IS NULL{condition})
  THEN RAISE EXCEPTION 'decision % has no evidence of its own', d
       USING ERRCODE = 'check_violation', CONSTRAINT = 'decision_needs_evidence';
  END IF;
  RETURN NULL;
END $$
"""


def _rule(condition: str) -> None:
    op.execute(_RULE.replace("{condition}", condition))


def upgrade() -> None:
    op.execute(
        "ALTER TABLE decision_evidence ADD COLUMN purpose text NOT NULL DEFAULT 'decision' "
        "CHECK (purpose IN ('decision', 'reference'))"
    )
    _rule(" AND e.purpose = 'decision'")


def downgrade() -> None:
    _rule("")
    op.execute("ALTER TABLE decision_evidence DROP COLUMN purpose")
