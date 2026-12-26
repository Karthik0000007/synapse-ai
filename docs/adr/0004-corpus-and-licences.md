# ADR-0004: Public corpus and licences

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
Synapse must be demonstrated and evaluated on real engineering decisions. Only public repositories whose licence permits it, and synthetic data, may be used. Imported text is stored, chunked, shown to users and may be sent to an LLM provider, so the licence must allow copying and modification.

## Options
1. **Large repositories with everything** (issues, pull requests, discussions). This is realistic, but Backstage alone has about 30,000 issues and pull requests. That means personal data from thousands of contributors and far more API calls than the demo needs.
2. **ADR folders of a few permissively licensed repositories**, files only. Small, high-signal, and with little personal data.
3. **Synthetic data only.** Full control, but nothing real to show, and synthetic text is usually easier to search.

## Decision
Option 2, plus a synthetic company in `data/synthetic/` for what public ADRs rarely contain: Japanese text, incidents, contradictions, restricted documents and attempted prompt injection. Every synthetic file is marked 架空のデータ. Results for public and synthetic data are always reported separately. Every repository is listed in `data/corpus.yaml` with its licence, purpose and paths. The connector refuses any repository not listed there (`UnknownRepositoryError`).

| Repository | Licence (GitHub licence API, 2026-12-22) | Paths | Why |
|---|---|---|---|
| `backstage/backstage` | Apache-2.0 | `docs/architecture-decisions/` (template excluded) | 16 ADRs, including the real supersession **ADR013 → ADR014** |
| `thomvaill/log4brains` | Apache-2.0 | `docs/adr/` | A second ADR style (log4brains/MADR) |
| `alphagov/govuk-aws` | MIT | `docs/architecture/decisions/` | 40+ short ADRs; the repository is archived, so its history is final |

Candidates rejected: `adr/madr` and `npryce/adr-tools`. The licence API reports `NOASSERTION` for both; they may be acceptable, but they were not checked by hand.

Issues and pull requests are off for all three (`issues: false`, `pulls: false`). The connector supports them, and the tests cover them with synthetic fixtures.

## Test fixtures
- `backend/tests/fixtures/github/contents_*.json`: trimmed real API responses from `backstage/backstage`, recorded 2026-12-22. ADR001 is Apache-2.0 content.
- `issues_*.json`, `comments_*.json`, `pulls.json`: synthetic, in the REST API's shape, with placeholder logins (`octocat`, `hubot`), so that no real person's handle or words are committed.

## Measured
`make ingest REPO=backstage/backstage`, twice, against the live API without a token, on 2026-12-22:
- run 1: `created=16 updated=0 unchanged=0 failed=0`;
- run 2: `created=0 updated=0 unchanged=16 failed=0`.

## Consequences
- Every corpus file is fetched on every run (one request per file). The checksum makes unchanged files a no-op. With the anonymous limit of 60 requests per hour, about three Backstage runs fit in an hour; a token raises the limit to 5,000.
- Licence attribution for imported documents is the source URL stored on every document. The README must credit the three projects.
- Adding a repository means changing this ADR and `data/corpus.yaml` in the same commit.

## What would change our mind
- An evaluation category (e.g. "relationships and history") that cannot reach 15 questions from ADR folders alone. Then enable issues for one repository, with a label filter.
- A licence change upstream. Re-check before each release.
