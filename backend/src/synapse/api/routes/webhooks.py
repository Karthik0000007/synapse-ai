"""GitHub push events start an import. The body is only trusted after its HMAC is checked."""

import hashlib
import hmac
import json
import re

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import text

from synapse.api.context import ServicesDep
from synapse.api.errors import ApiError
from synapse.api.limits import WEBHOOK, check
from synapse.db.session import tenant_session
from synapse.ingestion.jobs import create_job
from synapse.worker.names import RUN_IMPORT_JOB

router = APIRouter(prefix="/api/webhooks", tags=["webhooks"])

MAX_BODY = 5 * 1024 * 1024
EVENTS = frozenset({"push", "issues", "issue_comment", "pull_request"})
_DELIVERY = re.compile(r"[0-9A-Za-z-]{1,64}")


class Received(BaseModel):
    queued: int


async def _body(request: Request) -> bytes:
    body = b""
    async for part in request.stream():
        body += part
        if len(body) > MAX_BODY:
            raise ApiError(413, "too_large")
    return body


@router.post("/github", status_code=202)
async def github(request: Request, svc: ServicesDep) -> Received:
    secret = svc.settings.github_webhook_secret.get_secret_value()
    if not secret:
        raise ApiError(404, "not_found")
    await check(svc.redis, WEBHOOK, request.client.host if request.client else "unknown")
    body = await _body(request)
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    given = request.headers.get("x-hub-signature-256", "")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise ApiError(401, "bad_signature")
    delivery = request.headers.get("x-github-delivery", "")
    if not _DELIVERY.fullmatch(delivery):
        raise ApiError(422, "invalid_request")
    if request.headers.get("x-github-event") not in EVENTS:
        return Received(queued=0)
    try:
        name = json.loads(body)["repository"]["full_name"]
    except (ValueError, KeyError, TypeError):
        raise ApiError(422, "invalid_request") from None

    async with tenant_session(None, None, "app") as s:
        rows = await s.execute(
            text("SELECT organization_id, id FROM webhook_repositories(:n)"), {"n": str(name)}
        )
        targets = [(row.organization_id, row.id) for row in rows]
    for org_id, repository_id in targets:
        # GitHub repeats a delivery after a timeout. The same id gives the same job, and a job
        # is run by one worker only, so sending the message twice is harmless.
        job_id = await create_job(org_id, repository_id, f"github:{delivery}", role="app")
        svc.enqueue(RUN_IMPORT_JOB, str(org_id), str(job_id))
    return Received(queued=len(targets))
