# Low-level design

How extraction, review, search and answering work inside. For the overview, see [architecture](architecture.md).

## Extraction
`extraction/pipeline.py`, called by the worker for each new or changed document.

```mermaid
flowchart LR
  D[(document)] --> S[segments that fit the model]
  S --> M[[model: decisions with quotes]]
  M --> V{verify_evidence:<br/>words found exactly once?}
  V -->|no| X[statement dropped]
  V -->|yes| N[(pending decision)]
  N --> P[a person reviews]
```

1. **Read** the text in one transaction. No transaction is open while the model works.
2. **Skip** if this text was already processed by the same model, prompt and schema.
3. **Split** only if the document does not fit the model: at headings, then between paragraphs.
4. **Ask.** The instructions are a system message. The document is a separate message between random markers. The model has no tools and sees one document.
5. **Verify** every quote (`extraction/evidence.py`, [ADR-0009](adr/0009-statement-level-provenance.md)). An `explicit` statement without a valid quote is dropped. A decision without any valid evidence is dropped.
6. **Store** in one transaction. If the document changed in the meantime, the result is thrown away. Decisions that a person already reviewed are kept, and overlapping new ones count as duplicates.
7. **Connect.** "ADR-0004 replaces this" is stored as a reference and becomes an edge as soon as the other decision exists.

| Failure | What happens |
|---|---|
| Provider down, slow or rate limited | The task is repeated with growing pauses, five times. Then the failure is on the dashboard |
| Output does not match the schema | One attempt to repair it, then recorded as `invalid_output` |
| Message lost, or no provider was set at import | An hourly task finds documents that were never extracted |

## Review
`knowledge/review.py`. A change carries the version that the reviewer saw. If somebody was faster, the API answers `409 stale_version` and the page shows the new state. Approving, rejecting, editing and connecting decisions write to the audit log. When a reviewer writes a documented statement, its quote goes through the same `verify_evidence`.

`SUPERSEDES` changes the older decision to 置き換え済み. The database refuses circles, including ones that pass through decisions the reviewer cannot see.

## Search
`retrieval/pipeline.py` runs one *stage*. The evaluation runs the same code as production.

| Stage | Ranking |
|---|---|
| R0 | PostgreSQL full-text search, the baseline |
| R1 | BM25 over Sudachi terms, computed in SQL |
| R2 | Embeddings, exact cosine distance |
| R3 | R1 and R2 joined by reciprocal rank fusion: score = Σ 1 / (k + rank) |
| R4 | R3, plus one step through the decision graph |
| R5 | R4, with the best candidates sorted again by a reranker |

- **Terms.** Sudachi's normalised forms make 引越し and 引っ越し, or ｻｰﾊﾞ and サーバー, equal. Particles and auxiliary verbs are dropped. A chunk is indexed with its title and outer headings.
- **Access.** Every query runs in the asking person's database session. N, document frequency and average length in BM25 are computed over what that person may read, so scores reveal nothing about hidden documents.
- **Graph step.** "Why did we drop MongoDB?" matches the old document, but the answer is in the decision that replaced it. The step follows `SUPERSEDES` in both directions and shared entities, up to a small limit.
- **Without an embedding model** (the default) the system uses R1 and the graph step.

## Answering
`answering/service.py`:

```mermaid
flowchart LR
  Q[question] --> R[search as the asking person]
  R --> G1{gate 1:<br/>enough evidence?}
  G1 -->|no| A[abstain]
  G1 -->|yes| M[[model]]
  M --> V[validate citations]
  V --> G2{gate 2:<br/>any claim left?}
  G2 -->|no| A
  G2 -->|yes| O[answer with quotes]
  M -.->|provider fails| P[passages without an answer]
```

The evidence consists of statements of approved decisions and the passages found, each with an ID such as `E3`. `answering/citations.py` then applies these rules in order:
1. An ID that was not supplied is removed.
2. A claim without a valid ID is removed, also when it is marked as inferred.
3. A documented claim that rests only on inferred statements becomes inferred.
4. Without claims, the answer is an abstention that says what is missing.
5. If a cited decision was replaced, the answer names the replacement.

**What this does not prove.** The citation exists and was supplied. Whether the passage supports the claim is a question for people ([method](evaluation-methodology.md)).

## Import and deletion
The import is described in [architecture](architecture.md#ingestion-flow), deletion in [ADR-0010](adr/0010-deletion-removes-derived-decisions.md).
