# ADR-0002: PostgreSQL for records, search, vectors and the graph

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
Synapse stores documents, full-text postings, embeddings and a graph of decisions. Every one of them must follow the same access rules, and deleting a document must delete everything made from it.

## Options
1. **PostgreSQL for everything**, with pgvector for embeddings and ordinary tables for the graph.
2. **PostgreSQL plus Neo4j plus a vector database.** Each is stronger at its own job. Every access rule and every deletion then exists three times, and the three stores can disagree.
3. **PostgreSQL with PGroonga** for Japanese full-text search. Fast and mature, but it is an extra extension, and its ranking is not BM25 over our own Sudachi terms.

## Decision
Option 1.
- **Access rules:** row-level security covers chunks, search terms, embeddings, decisions and edges in one place ([ADR-0003](0003-row-level-security.md)).
- **Deletion:** foreign keys remove derived rows in the same transaction ([ADR-0010](0010-deletion-removes-derived-decisions.md)).
- **Graph:** every vertex has a row in `graph_nodes`, so an edge has real foreign keys. Our questions need one step from a decision ("what replaced this?"), not long paths.
- **Search:** BM25 is a SQL query over `term_postings`. Terms come from Sudachi, the same for documents and questions.
- **Vectors:** exact search, without an approximate index.

## Consequences
- One backup contains everything, and a restore is consistent.
- BM25 in SQL reads all postings of the query terms. The cost grows with the size of one organisation.
- Exact vector search grows linearly in the same way.

## What would change our mind
- Retrieval p95 above 500 ms at the size of a real customer. First add an HNSW index, then consider PGroonga.
- Questions that need paths of many steps.
