# Performance report

**Date:** 26 December 2026. [Raw reports](../evaluation/reports/)

## Machine and conditions
| | |
|---|---|
| Computer | Laptop, 12th-generation Intel processor with 16 threads, 8 GB of memory, Windows 11 |
| Database | PostgreSQL 18 in Docker Desktop, which had 4.8 GB of memory in total |
| Also running | Two small Kubernetes clusters that kept one to two processor cores busy. Less than 1 GB of memory was free |

These are not server conditions. They show where the limits lie and how load changes the times. They do not predict the speed of a deployment.

## Search under load
Several people ask at the same time, without pause: 60 questions for each row. The large corpus is the evaluation corpus copied 40 times. Every word is then in many documents, which is harder for BM25 than real text of the same size.

<!-- begin:load -->
| Stage | Model | Documents | Passages | At once | p50 | p95 | Per second |
| --- | --- | --- | --- | --- | --- | --- | --- |
| R1 | – | 71 | 223 | 1 | 29 ms | 49 ms | 31.7 |
| R1 | – | 71 | 223 | 5 | 47 ms | 110 ms | 93.4 |
| R1 | – | 71 | 223 | 10 | 81 ms | 178 ms | 103.5 |
| R1 | – | 3,040 | 9,120 | 1 | 50 ms | 103 ms | 17.4 |
| R1 | – | 3,040 | 9,120 | 5 | 78 ms | 151 ms | 56.7 |
| R1 | – | 3,040 | 9,120 | 10 | 283 ms | 618 ms | 31.7 |
| R4 | ruri-v3-130m | 71 | 223 | 1 | 182 ms | 339 ms | 4.8 |
| R4 | ruri-v3-130m | 71 | 223 | 5 | 519 ms | 848 ms | 8.9 |
| R4 | ruri-v3-130m | 71 | 223 | 10 | 1314 ms | 2574 ms | 6.1 |
| R4 | ruri-v3-130m | 3,040 | 9,120 | 1 | 381 ms | 621 ms | 2.4 |
| R4 | ruri-v3-130m | 3,040 | 9,120 | 5 | 768 ms | 1509 ms | 5.8 |
| R4 | ruri-v3-130m | 3,040 | 9,120 | 10 | 1586 ms | 2637 ms | 5.8 |
<!-- end:load -->

**Against the target of p95 ≤ 500 ms:**
- **BM25 (R1) meets it**, except with ten people at once on the large corpus.
- **With vectors and the graph (R4) it is met only for one person on the small corpus.** Two parts cost the most:
  - *Turning the question into a vector* dominates on the small corpus. The model runs on the processor, one question at a time, so people wait for each other. A graphics processor or a separate model server would remove that queue.
  - *Comparing vectors* dominates on the large corpus with one or five people, because the search is exact and reads every vector.

## A bug that this test found
Before the fix, some searches in the large organisation took **more than 20 seconds**, although the same search alone took a fraction of a second.

- **Cause:** pooled connections serve all organisations. After a few runs, PostgreSQL reuses the plan of a prepared statement. Row-level security makes the size of the organisation part of the plan. A plan made for 223 passages was therefore used for 9,120, and scanned them all again for each hit.
- **Effect in production:** a small customer's searches could have made a large customer's search unusable.
- **Fix:** every query is planned for the organisation that asks (`plan_cache_mode=force_custom_plan`), and the corpus statistics are computed once per search. JIT compilation is off, because it compiled every access rule again for each short query. A test checks these settings.

The times before and after are in [this report](../evaluation/reports/2026-12-26-plan-reuse.json). A test with a single organisation would not have shown the problem.

## Restore
A backup of the demo data (76 documents, 42 decisions, 236 KB) was restored into a new database in **6 seconds**. The number of rows in every table, the access policies and the triggers were the same as in the original. This is a very small database. Repeat `make restore-check` with real data to learn the real duration.

## Generation
Not measured. It depends on the provider, and no hosted provider has been called yet. The local model did not fit beside the database on this machine. A question that takes longer than the time limit gets the passages without a written answer.

## What would come first at 100,000 documents
1. **An approximate index (HNSW) for vectors.** The search is exact today and reads every vector of the organisation.
2. **Fewer access checks per hit.** BM25 checks the document's access rule for each posting and again for each passage.
3. **A search server for BM25**, if the terms of a question occur in very many passages ([ADR-0002](adr/0002-postgresql-for-vectors-and-graph.md)).
