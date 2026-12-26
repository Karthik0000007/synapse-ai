# ADR-0005: ruri-v3-130m as the recommended embedding model

- **Status:** Accepted, on development questions that no person has checked yet
- **Date:** 2026-12-26

## Context
BM25 finds words. It cannot connect a Japanese question to an English document, and it reached only 2 of 7 cross-language questions in the first five results. Embeddings can. The model must run on a CPU, may be used commercially, and must handle Japanese and English.

## Options
| Model | Dimensions | Licence | Measured? |
|---|---|---|---|
| `intfloat/multilingual-e5-small` | 384 | MIT | Yes |
| `cl-nagoya/ruri-v3-130m` | 512 | Apache-2.0 | Yes |
| `BAAI/bge-m3` | 1,024 | MIT | No: supported, but too large for the 8 GB development machine |
| `pfnet/plamo-embedding-1b` | 2,048 | Apache-2.0 | No: too large as well. Its model card describes a Japanese model |

## Measurements
All numbers are in the [evaluation report](../evaluation-report.md). With vectors alone, ruri found more of the labelled passages than e5-small, and the paired difference is larger than its uncertainty.

The gain does not come from Japanese, where e5-small did slightly better. It comes from questions in one language about documents in the other: ruri placed 6 of 7 in the first five results, e5-small 2 of 7. From a *Japanese* model that was not expected. Seven questions are few, so it may not hold on other documents.

After fusion with BM25, the two models are equally good within the uncertainty.

## Decision
- **`cl-nagoya/ruri-v3-130m` is recommended** and is the default of `make eval`.
- **Embeddings stay optional.** Without them, Synapse uses BM25 and the graph, needs no model download and starts on a small server.
- Each model is pinned to a commit, and is used with the prefixes from its model card. Vectors of different models never mix: a change of model needs `make embed`.

## Consequences
- The image grows by several hundred megabytes, and the API and the worker each load the model.
- Search is exact, without an approximate index. The [performance report](../performance-report.md) shows at which size that becomes slow.

## What would change our mind
- A person checks the questions, and the difference disappears.
- bge-m3 or PLaMo-Embedding, measured on a larger machine, is clearly better.
