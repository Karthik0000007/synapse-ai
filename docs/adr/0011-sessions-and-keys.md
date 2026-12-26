# ADR-0011: Server-side sessions, and which process holds which key

- **Status:** Accepted
- **Date:** 2026-12-24

## Context
People log in with a browser. Access must end at once when a colleague leaves or a session is stolen. The processes need several secrets: database passwords, a GitHub token, and the key of a model provider.

## Options for sessions
1. **Signed tokens (JWT).** No storage, but a token stays valid until it expires, or needs a list of revoked tokens, which is storage again.
2. **Sessions in Redis.** One lookup per request, and deleting the session ends it.
3. **Single sign-on.** What a company will want in the end. It needs an identity provider for every installation, so it is not in this version.

## Decision
- **Option 2.** The cookie holds a random token. Redis holds only its hash, so a copy of Redis does not log anybody in. The cookie is `__Host-`, `Secure`, `HttpOnly` and `SameSite=Lax`. A session ends after 8 hours without use and after 24 hours at the latest.
- **Membership and role are read from the database on every request,** not from the session. Removing a member works from their next request.
- **Changes need two things:** a CSRF token from the session, and an `Origin` that is on the list.
- **Passwords** are hashed with argon2id. Unknown addresses take the same time and give the same message as wrong passwords.
- **Keys:** each container gets only what it uses.

| Secret | API | Worker | Admin and migration |
|---|---|---|---|
| Database password | `synapse_app` | `synapse_worker` | `synapse_owner` |
| GitHub token | no | yes | yes |
| Webhook secret | yes | no | no |
| Provider key | yes | yes | yes |

## Consequences
- The API needs the provider key because it writes answers while the person waits. A separate answer service would remove it from the internet-facing process, at the cost of one more process.
- Redis keeps sessions in memory only. After a restart everybody logs in again.

## What would change our mind
- A customer needs single sign-on (OIDC). The session store stays, and only the login changes.
- Two processes that face the internet, or an audit that asks for the key to be isolated.
