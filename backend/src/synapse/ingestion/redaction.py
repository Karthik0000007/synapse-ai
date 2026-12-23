"""Changes allowed to imported text before it is stored (PLAN.md Task 4, Step 3).

1. CRLF becomes LF.
2. Email addresses become a fixed placeholder.
3. GitHub handles become `@user-` plus the first 8 hex characters of an HMAC. The HMAC key
   is derived per organisation, so the same handle gets the same pseudonym within one
   organisation but different pseudonyms across organisations.

Nothing else changes. In particular the text is never NFKC-normalised: every offset stored
later refers to exactly this text.

Known limitation: code decorators such as `@Override` look like handles and are
pseudonymised too. Package scopes such as `@types/node` are left alone.
"""

import hashlib
import hmac
import re
from uuid import UUID

EMAIL_PLACEHOLDER = "[redacted-email]"

_EMAIL = re.compile(
    r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*\.[A-Za-z]{2,}\b"
)
# GitHub usernames: 1-39 alphanumerics or single hyphens, not starting or ending with one.
# Not preceded by a word character (an email's local part), and not followed by `/` (a scope).
_HANDLE = re.compile(
    r"(?<![\w@./`+-])@(?!user-[0-9a-f]{8}(?![\w-]))"
    r"([A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38})(?![\w/@-])"
)


def organization_key(secret: str, org_id: UUID) -> bytes:
    if not secret:
        raise ValueError("SYNAPSE_REDACTION_SECRET is not set")
    return hmac.new(secret.encode(), org_id.bytes, hashlib.sha256).digest()


def pseudonym(handle: str, key: bytes) -> str:
    digest = hmac.new(key, handle.lower().encode(), hashlib.sha256).hexdigest()
    return f"@user-{digest[:8]}"


def redact(text: str, key: bytes) -> str:
    text = _EMAIL.sub(EMAIL_PLACEHOLDER, text)
    return _HANDLE.sub(lambda m: pseudonym(m.group(1), key), text)


def prepare_content(text: str, key: bytes) -> str:
    return redact(text.replace("\r\n", "\n"), key)
