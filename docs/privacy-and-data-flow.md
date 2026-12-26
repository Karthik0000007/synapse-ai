# Privacy and data flow

**This project has not had a legal assessment.** This page describes what the software does, so that an organisation can assess it.

## What is stored
| Data | Purpose | Where | Kept |
|---|---|---|---|
| Documents from listed repositories | Evidence for decisions | PostgreSQL | Until deleted, or for the organisation's retention period |
| Decisions, statements, links | The product | PostgreSQL | As long as every document they came from |
| Search terms and embeddings | Search | PostgreSQL | As long as the document |
| Email address, password hash, language | Login | PostgreSQL | Until the account's last organisation is deleted |
| Session (hashed token) | Login | Redis, memory only | 8 hours without use, at most 24 hours |
| Audit log: who, when, which ID | Accountability | PostgreSQL | Until the organisation is deleted |
| Questions | Answering | **Not stored** | The audit log records *that* somebody asked, not what |
| Hash of a deleted document's key | Stops it from returning | PostgreSQL | Until the repository is removed |

Each repository records why it is processed (`processing_purpose`), and the dashboard shows it.

## Before storage
Email addresses become `[redacted-email]`. GitHub handles become stable pseudonyms, different in each organisation. **Names in running text are not removed.** Import only repositories where that is acceptable.

## What leaves the server
| Receiver | What it gets | When |
|---|---|---|
| GitHub | Requests for listed repositories | On import |
| Model provider | The text of a document; or a question with the passages that the asking person may read | Only if `SYNAPSE_LLM_PROVIDER` is set |
| Hugging Face | A request for the model files | Once, if vector search is switched on |

| Provider and plan | Trains on inputs | Processed in | Rule in Synapse |
|---|---|---|---|
| Ollama | No | This machine | Allowed |
| Sakura AI Engine | No, according to the provider | Japan | Allowed |
| PLaMo Standard | No, according to the provider | See the provider's terms | Allowed when `SYNAPSE_PLAMO_PLAN=standard` |
| PLaMo Free | **Yes.** Its terms forbid personal information | See the provider's terms | Refused unless the organisation allows training providers. Use it only for public or synthetic text that has been checked for names |

Provider facts were read on 24 December 2026. Check them again before use. Synapse sends no analytics, and the telemetry of Next.js and Grafana is switched off.

## Deletion
- **A document** (administrators, on the document's page): its text, chunks, search terms, embeddings, every decision resting on it, and names that no other document mentions. A hash keeps it from being imported again. Cached model replies are cleared.
- **An organisation** (`synapse-admin delete-org`): everything above, the audit log, sessions, and users who belong to no other organisation.
- **Retention:** with `retention_days` set, a daily job at 03:00 Japan time deletes documents that were last imported before the limit.
- **Backups** keep deleted data for up to 30 days (`BACKUP_DAYS`). After a restore, the recorded deletions are applied again ([runbook](runbook.md#restore-a-backup)).

Tests count the rows of every table before and after: `backend/tests/integration/test_deletion.py`.

## Japanese law
The Act on the Protection of Personal Information (個人情報保護法) was amended in 2026: passed on 10 July, promulgated on 17 July, in force within two years of promulgation. An operator should clarify at least:
1. the purpose of use for each repository;
2. whether sending text to a provider is entrustment (委託) or provision to a third party, and whether it leaves Japan;
3. how to answer requests for disclosure, correction and deletion.

Synapse is a record of decisions, not of people. It has no feature that measures or ranks individuals.
