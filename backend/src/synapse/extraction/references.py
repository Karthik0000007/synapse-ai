"""Matches references such as `ADR-0004` to decisions, as *pending* SUPERSEDES edges.

An edge is created only when the reference names exactly one document of the same repository
and that document holds exactly one decision. Anything else stays an unresolved reference:
nothing is guessed. A reviewer approves the edge before it has any effect.
"""

import re
import unicodedata
from pathlib import PurePosixPath
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_NUMBERED = re.compile(r"\A(?:adr|rfc)?[-_ #]*0*(\d{1,6})\Z", re.I)
_FILE_NUMBER = re.compile(r"\A(?:adr|rfc)?[-_ ]*0*(\d{1,6})(?=[-_. ]|\Z)", re.I)


def _plain(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def matches(reference: str, external_key: str, title: str) -> bool:
    wanted = _plain(reference)
    number = _NUMBERED.match(wanted)
    if number:
        actual = _FILE_NUMBER.match(PurePosixPath(external_key).stem)
        return actual is not None and actual.group(1) == number.group(1)
    return wanted in {_plain(title), _plain(PurePosixPath(external_key).name), _plain(external_key)}


async def resolve_references(s: AsyncSession, org_id: UUID, repo_id: UUID) -> int:
    """Create the missing pending edges of one repository. Returns how many were created."""
    rows = (
        await s.execute(
            text(
                "SELECT DISTINCT d.id, doc.external_key, doc.title FROM decisions d "
                "JOIN decision_evidence e ON e.decision_id = d.id AND e.statement_id IS NULL "
                "JOIN source_documents doc ON doc.id = e.document_id "
                "WHERE doc.repository_id = :r AND d.review_status <> 'rejected'"
            ),
            {"r": repo_id},
        )
    ).all()
    references = (
        await s.execute(
            text(
                "SELECT r.decision_id, r.direction, r.reference FROM decision_references r "
                "WHERE r.decision_id = ANY(:ids)"
            ),
            {"ids": list({row[0] for row in rows})},
        )
    ).all()
    created = 0
    for decision_id, direction, reference in references:
        targets = {i for i, key, title in rows if matches(reference, key, title)}
        if len(targets) != 1 or decision_id in targets:
            continue
        other = targets.pop()
        new, old = (decision_id, other) if direction == "supersedes" else (other, decision_id)
        added = await s.execute(
            text(
                "INSERT INTO relationships (organization_id, source_node_id, target_node_id, "
                "relationship_type, provenance) VALUES (:o, :new, :old, 'SUPERSEDES', 'explicit') "
                "ON CONFLICT DO NOTHING RETURNING 1"
            ),
            {"o": org_id, "new": new, "old": old},
        )
        created += added.scalar_one_or_none() or 0
    return created
