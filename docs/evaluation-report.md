# Evaluation report

**Date:** 26 December 2026. [How it is measured](evaluation-methodology.md) · [Raw reports](../evaluation/reports/)

> **These results are provisional.** The questions are drafts written by an AI model, and **no person has checked any of them**. Only the 40 development questions were used. The 80 test questions have not been touched: they are for one final run, after a person has checked them.

## Summary
1. **Japanese needs word analysis.** PostgreSQL's own full-text search found none of the labelled passages for the Japanese questions. BM25 over Sudachi terms found most of them.
2. **Embeddings help with questions across languages.** `ruri-v3-130m` is the better of the two models measured.
3. **Fusing both rankings is not better than vectors alone** on these questions. The difference is two questions.
4. **The decision graph completes histories.** It never changes the first five results, by design, but it raised the evidence for history questions from 0.95 to 1.00. That is one passage of one question.
5. **The small reranker makes results worse,** so it is not used.
6. **The evaluation found a serious bug**, described [below](#a-bug-that-this-evaluation-found).

## Targets
| Target | Result | Met? |
|---|---|---|
| Evidence Recall@5 ≥ 85% | 84% with the recommended setup (R4, ruri); 94% of the passages reach the model | **Just missed** |
| Cross-language Recall@5 ≥ 80% | 57% (R4, ruri), 7 questions. Vectors alone: 86% | **No** |
| Citation correctness ≥ 95%, judged by a person | Not measured: needs a person | – |
| Correct abstention ≥ 90% | Not measured with a real model | – |
| Retrieval p95 ≤ 500 ms without reranking | See the [performance report](performance-report.md) | Partly |
| End to end p95 ≤ 10 s | Not measured with a real provider | – |
| Cross-tenant tests 100%, duplicates on replay 0 | Automated tests, run on every change | Yes |

## Search: labelled passages in the first five results
Recall@5 with its 95% interval, 35 questions: 15 Japanese, 13 English, 7 in the other language than the document.

<!-- begin:search-en -->
| Search | Model | All | Japanese | English | Other language | p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| R0 PostgreSQL full-text search | – | 0.10 (0.01–0.20) | 0.00 (0.00–0.00) | 0.27 (0.08–0.50) | 0.00 (0.00–0.00) | 50 / 240 ms |
| R1 BM25 over Japanese word analysis | – | 0.74 (0.60–0.87) | 0.87 (0.70–1.00) | 0.85 (0.62–1.00) | 0.29 (0.00–0.57) | 175 / 347 ms |
| R2 Vectors only | multilingual-e5-small | 0.74 (0.59–0.86) | 0.92 (0.82–1.00) | 0.77 (0.54–1.00) | 0.29 (0.00–0.57) | 76 / 278 ms |
| R3 BM25 + vectors | multilingual-e5-small | 0.82 (0.70–0.93) | 0.92 (0.82–1.00) | 0.92 (0.77–1.00) | 0.43 (0.14–0.86) | 123 / 409 ms |
| R4 + decision graph | multilingual-e5-small | 0.82 (0.70–0.93) | 0.92 (0.82–1.00) | 0.92 (0.77–1.00) | 0.43 (0.14–0.86) | 146 / 343 ms |
| R5 + reranking | multilingual-e5-small | 0.71 (0.57–0.86) | 0.80 (0.60–0.97) | 0.77 (0.54–1.00) | 0.43 (0.14–0.71) | 759 / 1627 ms |
| R2 Vectors only | ruri-v3-130m | 0.89 (0.79–0.98) | 0.88 (0.72–1.00) | 0.92 (0.77–1.00) | 0.86 (0.57–1.00) | 123 / 375 ms |
| R3 BM25 + vectors | ruri-v3-130m | 0.84 (0.71–0.94) | 0.88 (0.72–1.00) | 0.92 (0.77–1.00) | 0.57 (0.14–0.86) | 113 / 237 ms |
| R4 + decision graph | ruri-v3-130m | 0.84 (0.71–0.94) | 0.88 (0.72–1.00) | 0.92 (0.77–1.00) | 0.57 (0.14–0.86) | 160 / 342 ms |
| R5 + reranking | ruri-v3-130m | 0.71 (0.57–0.86) | 0.80 (0.60–0.97) | 0.77 (0.54–1.00) | 0.43 (0.14–0.71) | 1352 / 3164 ms |
<!-- end:search-en -->

The times come from a laptop that was running other work. They show orders of magnitude only.

## Which differences are real?
The intervals above overlap, but both sides answer the same questions, so the difference can be tested question by question.

<!-- begin:paired -->
| From | To | Recall@5 | Better | Worse | Clear difference? |
| --- | --- | --- | --- | --- | --- |
| R0 | R1 | +0.64 (+0.49 to +0.79) | 24 | 0 | yes |
| R1 | R2 multilingual-e5-small | -0.01 (-0.16 to +0.15) | 5 | 4 | no |
| R1 | R2 ruri-v3-130m | +0.15 (+0.04 to +0.26) | 6 | 0 | yes |
| R2 multilingual-e5-small | R2 ruri-v3-130m | +0.16 (+0.03 to +0.29) | 6 | 1 | yes |
| R1 | R3 ruri-v3-130m | +0.09 (+0.01 to +0.19) | 4 | 0 | yes |
| R3 multilingual-e5-small | R3 ruri-v3-130m | +0.01 (-0.04 to +0.09) | 1 | 1 | no |
| R2 ruri-v3-130m | R3 ruri-v3-130m | -0.06 (-0.14 to +0.00) | 0 | 2 | no |
| R4 multilingual-e5-small | R5 multilingual-e5-small | -0.11 (-0.24 to +0.01) | 1 | 6 | no |
| R4 ruri-v3-130m | R5 ruri-v3-130m | -0.12 (-0.24 to -0.03) | 0 | 5 | yes |
<!-- end:paired -->

"Clear" means that the 95% interval of the difference excludes zero. With nine comparisons, one of them may look clear by chance.

## Evidence that a model would receive
A model receives the first five passages and the statements of the decisions behind them. This table counts the labelled passages in all of that.

<!-- begin:evidence-en -->
| Search | Model | All | Japanese | English | Other language | p50 / p95 |
| --- | --- | --- | --- | --- | --- | --- |
| R0 PostgreSQL full-text search | – | 0.11 (0.03–0.23) | 0.00 (0.00–0.00) | 0.31 (0.08–0.54) | 0.00 (0.00–0.00) | 50 / 240 ms |
| R1 BM25 over Japanese word analysis | – | 0.91 (0.80–0.99) | 0.98 (0.95–1.00) | 1.00 (1.00–1.00) | 0.57 (0.14–0.86) | 175 / 347 ms |
| R2 Vectors only | multilingual-e5-small | 0.85 (0.73–0.96) | 0.98 (0.95–1.00) | 0.85 (0.62–1.00) | 0.57 (0.14–0.86) | 76 / 278 ms |
| R3 BM25 + vectors | multilingual-e5-small | 0.94 (0.85–1.00) | 0.98 (0.95–1.00) | 1.00 (1.00–1.00) | 0.71 (0.43–1.00) | 123 / 409 ms |
| R4 + decision graph | multilingual-e5-small | 0.94 (0.86–1.00) | 1.00 (1.00–1.00) | 1.00 (1.00–1.00) | 0.71 (0.43–1.00) | 146 / 343 ms |
| R5 + reranking | multilingual-e5-small | 0.86 (0.74–0.97) | 1.00 (1.00–1.00) | 0.85 (0.62–1.00) | 0.57 (0.14–0.86) | 759 / 1627 ms |
| R2 Vectors only | ruri-v3-130m | 0.99 (0.98–1.00) | 0.98 (0.95–1.00) | 1.00 (1.00–1.00) | 1.00 (1.00–1.00) | 123 / 375 ms |
| R3 BM25 + vectors | ruri-v3-130m | 0.94 (0.85–1.00) | 0.98 (0.95–1.00) | 1.00 (1.00–1.00) | 0.71 (0.43–1.00) | 113 / 237 ms |
| R4 + decision graph | ruri-v3-130m | 0.94 (0.86–1.00) | 1.00 (1.00–1.00) | 1.00 (1.00–1.00) | 0.71 (0.43–1.00) | 160 / 342 ms |
| R5 + reranking | ruri-v3-130m | 0.89 (0.77–0.97) | 1.00 (1.00–1.00) | 0.85 (0.62–1.00) | 0.71 (0.43–1.00) | 1352 / 3164 ms |
<!-- end:evidence-en -->

The decisions of the synthetic company come from the list of planted facts. This is therefore the best case, with perfect extraction.

## What still goes wrong
Seven of the 35 questions miss at least one passage in the first five results of the recommended setup. `make eval-errors` lists the ranks.

| Question | What happened | Cause |
|---|---|---|
| Why was the audit log moved to PostgreSQL? (ja) | The decision section is first, its reason is 7th | Search prefers the section that *names* the topic. The reason, in a section of its own, repeats few of the words |
| The same question in English, about the Japanese document | Decision section first, reason 17th | The same, and BM25 finds English sections that share only common words |
| Why were secrets moved out of environment files? (en) | Decision section first, reason 23rd | The same |
| How did the storage of the audit log change? (ja) | Three of four decisions in the first five | Four short documents compete for five places. **The graph adds the missing one** |
| What was decided after the duplicate notifications? (ja) | The incident is first, the decision 9th | The decision's problem section is 2nd and took its place |
| Why did we change how secrets are kept? (Japanese question, English document) | Reason 8th. With vectors alone: 2nd | BM25 finds unrelated Japanese sections, and fusion lifts them |
| Why does Backstage avoid default exports? (Japanese question, English document) | Reason 6th. With vectors alone: 2nd | BM25 matches "Backstage" and "export" in neighbouring decision records |

In the first five cases the missing passage still reaches the model, through the decision that it belongs to. In the last two it does not.

**Unanswerable questions.** Search found *something* for all 5 of them. A search score therefore cannot decide whether an answer exists. That is left to the model and to the check of its citations.

## Tuning
50 trials each, for BM25 alone and for fusion. The interval of the gain includes zero in both cases, so the defaults stay ([ADR-0006](adr/0006-reranking.md)).

## A bug that this evaluation found
The graph seemed to change nothing at all. The reason was not the graph. For every decision that replaced an older one, Synapse quoted the sentence 「この決定はADR-0004を置き換える。」 as the proof of what had been decided. The sentence is real, but it does not support the claim. It was chosen because it stands first in the document.

Passages now carry a purpose, and such a sentence no longer counts as proof ([ADR-0009](adr/0009-statement-level-provenance.md)). The reports from before the fix are kept in `evaluation/reports/history/`. The citation check could not have caught this, because it only tests that a passage exists. That is why a person must judge citations before release.

## Not measured
- **The test questions**, which wait for a person.
- **A real language model:** extraction quality, correct and wrong abstention, faithfulness. A trial with `qwen2.5:3b` on the development machine ran out of memory together with the database, so it gave no result. In the few replies that arrived, the model changed the quoted text, and the quote check rejected those decisions. `make eval-extraction` and `make eval-answers` are ready for a larger machine or a hosted model.
- **PLaMo and Sakura**, for want of keys.
- **bge-m3, PLaMo-Embedding and bge-reranker-v2-m3,** which do not fit into the development machine.
