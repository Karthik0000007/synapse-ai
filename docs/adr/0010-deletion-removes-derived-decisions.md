# ADR-0010: Deleting a document deletes the decisions made from it

- **Status:** Accepted
- **Date:** 2026-12-24

## Context
Someone may ask for a document to be deleted, for example because it contains personal data. Decisions, search terms and embeddings repeat parts of it. The next import would also bring the document back.

## Options
1. **Mark as deleted.** Reversible, but the text is still there, and every query must remember the mark.
2. **Delete the document, keep the decisions.** The decisions would then have no source, which contradicts the purpose of Synapse.
3. **Delete the document and everything that rests on it.**

## Decision
Option 3, in one transaction, enforced by triggers and foreign keys.
- A decision with several sources is deleted when *any* of them is deleted, because its text may repeat that source. If its other documents still describe the decision, extracting them again finds it.
- Names of people and systems that no other document mentions are removed.
- If the deleted decision had replaced an older one, the older one is valid again, unless its own document says that it was replaced.
- **The document does not return.** `document_tombstones` keeps a hash of its key, never the title or the text. The importer skips it.
- **Backups** are handled at restore: recorded deletions are applied again.
- The audit log keeps that a deletion happened, with IDs only.

## Consequences
- Deletion cannot be undone. The interface says so before asking for confirmation.
- Reviewed work can be lost. The page shows how many decisions will go.
- A hash of a guessable key can be tested by somebody who already knows the key. We accept that, because without it the document would return.

## What would change our mind
- A legal duty to keep the record of a decision after its source is deleted.
