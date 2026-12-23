# Product requirements: Synapse AI (Project Denshō 伝承)

> Status: Milestone 1. The source of truth is `PLAN.md`. This document restates the product side of it for readers who will not read the whole plan.

## Problem
Engineering teams make decisions (which database, which library, why a service was split) and record them unevenly: in ADRs, issues, pull requests and Markdown, in Japanese and in English. A year later nobody can answer "why did we choose this?" without archaeology, and an LLM chatbot over the same documents will confidently invent an answer.

## Product
A bilingual (日本語 / English), multi-user web application that:
1. **imports** engineering documents from GitHub and Markdown;
2. **extracts** decisions, the statements behind them and the alternatives, each linked to the exact source passage;
3. lets people **review** extracted decisions before they are trusted;
4. **answers questions** with verified citations, or says plainly that the evidence is insufficient and what is missing.

## Users and roles
Roles are per organisation (`memberships.role`); one person can hold different roles in different organisations.

| Role | Can |
|---|---|
| member | search, ask, read decisions they are allowed to see |
| reviewer | the above, plus approve, reject and edit extracted decisions |
| admin | the above, plus manage repositories and members, and delete documents |

Organisations and users are created by an operator with `synapse-admin`, not through the web UI (v1).

## Product rules (non-negotiable; PLAN.md §3)
- An inferred rationale is never stored, displayed or worded as a documented fact.
- Every `explicit` statement has at least one evidence quote that exists in the stored source text.
- A reader sees a decision only if they can read **every** document it was derived from.
- Access control runs before any content reaches an LLM prompt. The model never decides access.
- Imported text is data. It cannot change instructions, call tools or trigger code.
- When evidence is insufficient, the assistant abstains and says what is missing.
- `confidence` is always labelled *extraction confidence*, never the probability of being true.

## Quality targets (measured later; PLAN.md §11)
These are targets, not results. No number goes into a document until a committed evaluation run produces it.
- Evidence Recall@5 ≥ 85%, and cross-language Recall@5 ≥ 80%.
- Citation correctness ≥ 95%, judged by a person.
- Correct abstention ≥ 90%, reported next to wrong abstention.
- Retrieval p95 ≤ 500 ms without reranking; end-to-end p95 ≤ 10 s.
- Cross-tenant tests 100%; duplicates on replay 0.

## Scope of v1
**In:** GitHub (files, issues, pull requests, discussions) and Markdown; review workflow; hybrid search; grounded answers; five screens (dashboard, explorer, graph, assistant, review); Japanese and English UI.

**Not in v1:** Slack, Teams, Jira, Confluence; Neo4j or a second vector database; Kubernetes; GNNs; fine-tuning; autonomous agents; employee monitoring.

## Privacy
- Only public, licensed repositories and synthetic data are used (ADR-0004).
- Email addresses are removed and GitHub handles are pseudonymised before anything is stored.
- `docs/privacy-and-data-flow.md` (Milestone 5) will describe the data flow and LLM providers.
- This project has **not** had a legal assessment.

## Milestone 1 status
Import works end to end (GitHub and Markdown), replay creates no duplicates, and tenant isolation is enforced by PostgreSQL RLS with tests. Extraction, review, search and answers arrive in Milestones 2–4.
