"""The ORM models must mirror the migrated schema (column names per table)."""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from synapse.db.models import Base


async def test_models_match_schema(owner_engine: AsyncEngine) -> None:
    async with owner_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public'"
                )
            )
        ).all()
    db: dict[str, set[str]] = {}
    for table, column in rows:
        db.setdefault(table, set()).add(column)

    for table in Base.metadata.sorted_tables:
        assert table.name in db, f"model {table.name} has no table"
        expected = db[table.name] - ({"password_hash"} if table.name == "users" else set())
        assert {c.name for c in table.columns} == expected, table.name
    assert {t.name for t in Base.metadata.sorted_tables} == set(db) - {"alembic_version"}
