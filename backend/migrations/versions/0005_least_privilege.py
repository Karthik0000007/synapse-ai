"""Two privileges that were wider than needed (ADR-0003).

- A user may change only their own language. The policy used to allow every colleague's row.
- The API reads the list of embedding models. Only the worker, which computes embeddings,
  adds to it.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "CREATE POLICY own_row ON users AS RESTRICTIVE FOR UPDATE TO synapse_app "
        "USING (id = app_user()) WITH CHECK (id = app_user())"
    )
    op.execute("REVOKE INSERT, UPDATE, DELETE ON embedding_models FROM synapse_app")


def downgrade() -> None:
    op.execute("GRANT INSERT, UPDATE, DELETE ON embedding_models TO synapse_app")
    op.execute("DROP POLICY IF EXISTS own_row ON users")
