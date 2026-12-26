# How Synapse is evaluated

The results are in the [evaluation report](evaluation-report.md). This page says how they are produced and how far they can be trusted.

## Data
| | Source | Size |
|---|---|---|
| Synthetic company | `data/synthetic/`: a fictional delivery company, mostly in Japanese | 60 documents |
| Public | `evaluation/corpus/backstage/`: the decision records of Backstage (Apache-2.0), a stored copy, so that every run sees the same text | 16 documents |
| Questions | `evaluation/questions/`: 40 for development, 80 for the final test | 120 |

Results are always shown separately for synthetic and public text, because synthetic text is usually easier.

The questions cover six kinds: finding a decision, reasons, alternatives, history, **questions without an answer**, and questions in one language about documents in the other. Each names the passages that answer it, copied word for word, and the role of the person who asks.

## Rules
1. **Tune only on the development questions.** A question never moves to the other set.
2. **The test questions are used once,** for a final result. The runner demands `CONFIRM=final` and records each use in `evaluation/reports/test-split-runs.log`.
3. **A person must check every question** by opening the source. `verified_by` holds their initials. A report states how many of its questions were checked.
4. **Counts and intervals always accompany a percentage.** With 10 questions, 9 correct is "90%", but the true value may lie between about 60% and 98%.
5. A number appears in a document only if a report in `evaluation/reports/` contains it.

**Current state:** all 120 questions are drafts written by an AI model from the sources. No person has checked them, so rule 3 is not met. The test questions have therefore not been used.

## Measures for search
A labelled passage counts as **found** when a result covers at least half of it.

| Measure | Meaning |
|---|---|
| Recall@5 | Of the labelled passages, the share found in the first five results |
| Evidence recall | The share found in everything a model would receive, which includes passages reached through the decision graph |
| MRR@5 | 1 divided by the position of the first correct result, averaged |
| No match | Of the questions without an answer, those for which search finds nothing at all |

Intervals for averages are 95% bootstrap intervals over questions, with a fixed seed. Intervals for shares are Wilson intervals. When two settings are compared, the same questions are compared in pairs.

Each stage (R0 to R5, see the [low-level design](low-level-design.md#search)) runs the code of the product, in the database session of the person who asks.

**The decision graph is given an advantage.** For search, the decisions of the synthetic company come from the list of planted facts, not from a model. Stage R4 therefore shows what the graph adds when extraction is perfect. How good extraction is, is measured separately.

## Measures for extraction
`make eval-extraction` compares what a real model extracts with the planted facts. A planted decision counts as found when the evidence of an extracted decision covers at least half of the planted sentence. Dates and "a reason is documented" are compared too. Titles are not compared, because that needs a person.

## Measures for answers
`make eval-answers` asks a real model. Two things are measured automatically, and always reported together:
- **correct abstention:** questions without an answer that Synapse refuses to answer;
- **wrong abstention:** questions with an answer that it refuses as well. A system that always refuses would be perfect in the first measure alone.

Two things need a person. The command writes a sheet with empty columns for them:
- **Citation correctness:** does the cited passage support the claim? (yes / partly / no)
- **Faithfulness,** 1 to 5: 5 = everything follows from the evidence; 4 = correct, with an unimportant addition; 3 = one unsupported detail; 2 = a main statement is unsupported; 1 = contradicts the evidence. A second person scores at least 20 answers, and the agreement is reported.

The program checks that a citation exists and was supplied. That is not the same as being right.

## Speed
`make load-test` measures search with 1, 5 and 10 people who ask without pause, on the evaluation corpus and on the same corpus repeated 40 times. Generation depends on the provider and is reported separately. The report names the machine and what else was running on it.

## Repeat a run
```sh
make eval STAGE=R1
make eval STAGE=R4 MODEL=cl-nagoya/ruri-v3-130m
```
After a run, `make results` writes the tables of the documents from the newest reports. Reports of older code are kept in `evaluation/reports/history/`.

A report contains the checksums of the corpus and the code, the model with its exact version, all settings, and the result of each question.
