# ADR-0006: No reranker, and default search parameters

- **Status:** Accepted, on development questions that no person has checked yet
- **Date:** 2026-12-26

## Context
Two more steps could improve the first five results: a cross-encoder that reads question and passage together, and tuning the parameters of BM25 and rank fusion. Both cost something: time for each question, or the risk of fitting 35 questions instead of the problem.

## Options and measurements
All numbers are in the [evaluation report](../evaluation-report.md).

1. **Reranking the best 20 passages** with `hotchpotch/japanese-reranker-tiny-v2`, a small Japanese model that a laptop CPU can run. Recall@5 fell, with either embedding model, and the median time rose several times over. With ruri the loss is clear. It hurt questions about reasons, about history and about Backstage most. The model was made for Japanese, and the Backstage documents are English.
2. **`BAAI/bge-reranker-v2-m3`**, the multilingual candidate. Not measured: it is too large for the 8 GB development machine.
3. **Tuning** four parameters (`k1`, `b`, `rrf_k`, `depth`) with 50 Optuna trials. The best settings gained a little, but the interval of the gain includes zero for BM25 as well as for fusion. The suggested values also contradict each other: `b` near 1 for BM25 alone, near 0 with vectors.

## Decision
- **No reranker** in the product. The stage stays in the evaluation, so another model can be tried with one command.
- **The usual defaults stay:** `k1` 1.2, `b` 0.75, `rrf_k` 60, `depth` 50.
- **Fusion stays, although vectors alone scored slightly higher.** The difference is two questions and not clear. Both are Japanese questions about English documents, where BM25 contributes only noise. Exact names, numbers and error codes, which BM25 finds and vectors blur, are hardly present in our questions, so the set cannot show what fusion is good for.

## Consequences
- Cross-language questions pay for this choice. It is the first thing to improve: give BM25 less weight when the question and the document are in different languages.
- Search does not need a second model in memory.

## What would change our mind
- A multilingual reranker gains more than its uncertainty and adds less than 300 ms.
- Checked questions with names and error codes show that fusion does not help there either.
