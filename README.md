# Synapse AI

[日本語](README.ja.md) · [Architecture](docs/architecture.md) · [Evaluation](docs/evaluation-report.md) · [Threat model](docs/threat-model.md)

**Synapse answers "why did we decide this?" and shows the passage that proves it.** It reads the places where engineering teams write decisions down (decision records, Markdown, GitHub issues and pull requests, in Japanese and English) and turns them into a reviewed record of what was decided and why.

![A question in Japanese and an answer with labelled, numbered statements](docs/images/answer.png)

A year after a decision, its reasons are scattered over documents in two languages. A chatbot over those documents invents whatever is missing. Synapse is built the other way round:

- **Every statement has a source.** The program looks up each quote in the original text. A quote that is not there, word for word, is thrown away.
- **Documented and inferred are never mixed.** Each sentence is labelled 文書に明記 (documented) or AIによる推定 (inferred by AI).
- **People decide.** An extracted decision counts only after a reviewer has approved it.
- **No evidence, no answer.** Synapse says what is missing instead of guessing.
- **Access is enforced by the database.** Text that you may not read never reaches the model, the search results or an error message.

## What it does

| | |
|---|---|
| **Import** | GitHub files, issues and pull requests, and Markdown folders. Repeated or interrupted imports create no duplicates. Email addresses are removed and GitHub handles replaced by pseudonyms before anything is stored |
| **Extract** | A language model proposes decisions, reasons, alternatives and links between decisions. PLaMo, Sakura AI Engine or a local model through Ollama |
| **Review** | Approve, reject, correct, and record that one decision replaced another. Old decisions stay readable |
| **Search** | BM25 over Japanese morphological analysis (SudachiPy), optional embeddings, and one step through the graph of decisions |
| **Answer** | Short statements with numbered sources. If the model is unavailable, you still get the passages |
| **Delete** | A deleted document takes everything derived from it along, does not return with the next import, and stays deleted after a backup is restored |

The interface is in Japanese and English, works with a keyboard alone, and uses [SmartHR UI](https://github.com/kufu/smarthr-ui).

| Graph of a decision | Review with the quoted passage |
|---|---|
| ![Graph](docs/images/graph.png) | ![Review](docs/images/review.png) |

## Made for Japanese text
- **Offsets survive Unicode.** `㍿` becomes `株式会社` under NFKC and shifts every later position. Synapse never normalises stored text. It keeps a map back to the original.
- **Search knows words, not spaces.** Full-width, half-width and spelling variants (サーバ / サーバー / ｻｰﾊﾞｰ) match. The evaluation shows the difference to PostgreSQL's own full-text search.
- **Dates** such as 令和5年2月14日 are read correctly. Times are shown in Japan time to Japanese users.
- **Rare characters** such as 𠮷 and emoji are quoted whole, although Python and JavaScript count them differently.
- **Data can stay in Japan** or on your own machine. A provider that trains on its input is refused unless an organisation allows it.

## Results
How often are the labelled passages among the first five results? 40 development questions in Japanese and English, 35 of them with an answer, over 76 documents. In brackets: the 95% interval.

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

- **Japanese needs word analysis:** PostgreSQL's own search found none of the passages for Japanese questions.
- **Embeddings mainly help across languages**, for example with a Japanese question about an English document.
- **What did not help is in the report too:** a small reranker made results worse, and fusion was not better than vectors alone.

The [evaluation report](docs/evaluation-report.md) lists missed targets, every failed question with its cause, and what was not measured. The tables are generated from the [raw reports](evaluation/reports/).

## Try it
You need Docker with Compose, GNU make and about 4 GB of free memory. On Windows, use Git Bash.

```sh
cp .env.example .env
# in .env:  SYNAPSE_LLM_PROVIDER=fake      a scripted model, no key needed
#           SYNAPSE_DEMO_PASSWORD=...      at least 12 characters
make up                                    # build and start; waits until healthy
make demo                                  # demo users and a fictional company with 60 documents
make extract REPO=synthetic/hayate-bin     # propose decisions
```

Open <http://localhost:3000> and log in as `reviewer@demo.synapse.example`. Approve a decision, then ask about it. The [demo script](docs/demo-script.md) leads through it in four minutes.

For real documents, set `SYNAPSE_LLM_PROVIDER` to `plamo`, `sakura` or `ollama`, and run `make ingest REPO=backstage/backstage`. Read [privacy and data flow](docs/privacy-and-data-flow.md) before you send documents to a provider.

## How it works

```mermaid
flowchart LR
  W[Web<br/>Next.js · ja / en] --> A[API<br/>FastAPI]
  A --> PG[(PostgreSQL + pgvector<br/>row-level security)]
  A -->|passages you may read| L[[Model provider]]
  A -->|tasks| R[(Redis)] --> K[Worker<br/>Celery]
  K --> GH[(GitHub)]
  K --> PG
  K -->|one document at a time| L
```

One Python package runs as API and worker. PostgreSQL holds the records, the search index, the vectors and the graph, so one set of access rules covers all of them. Chunking, BM25, rank fusion, quote verification and citation checks are our own code, without a framework.

| To learn about | Read |
|---|---|
| The design and its reasons | [Architecture](docs/architecture.md), [low-level design](docs/low-level-design.md), [database](docs/database-design.md), [decision records](docs/adr/) |
| Security and privacy | [Threat model](docs/threat-model.md), [privacy and data flow](docs/privacy-and-data-flow.md) |
| Quality | [Method](docs/evaluation-methodology.md), [results](docs/evaluation-report.md), [performance](docs/performance-report.md), [accessibility](docs/accessibility.md) |
| Running it | [Deployment](docs/deployment-guide.md), [runbook](docs/runbook.md), [production readiness](docs/production-readiness.md) |

## Development
```sh
make deps     # install dependencies
make test     # backend and web unit tests
make e2e      # browser tests against a stack of their own
make lint     # ruff, mypy, import rules, TypeScript, ESLint
make audit    # known vulnerabilities in dependencies
make help     # everything else
```

## Limits
- **No person has checked the benchmark questions yet,** so the results are provisional.
- **The Japanese texts were written by an AI model** and have not been reviewed by a fluent speaker.
- PLaMo and Sakura have been tested only against simulated replies.
- A checked citation proves that the passage exists, not that it supports the sentence. That stays the reader's judgement.
- No outside security review, no legal assessment, no single sign-on. See [production readiness](docs/production-readiness.md).
- Not included: Slack, Teams, Jira, Confluence.

## Future scope
The next steps towards use in Japanese companies, in this order:

1. **Japanese review.** A fluent speaker reads the interface, the synthetic documents and the Japanese README.
2. **Real models.** Measure extraction and answers with PLaMo and Sakura AI Engine instead of simulated replies.
3. **A checked benchmark.** People verify the draft questions. Then the 80 test questions, unused so far, are run for the final results.
4. **Security and legal review.** An outside security review and a legal assessment, including Japan's Act on the Protection of Personal Information (APPI), before Synapse handles a company's real data.

## How this was built
Synapse was built with [Claude Code](https://claude.com/claude-code). The owner set the goals, the constraints and the plan. Claude Code wrote the code, the tests, the documents and the synthetic data.

## Licence
[Apache-2.0](LICENSE). Imported documents keep their own licences: the demo uses decision records of [Backstage](https://github.com/backstage/backstage) (Apache-2.0), [log4brains](https://github.com/thomvaill/log4brains) (Apache-2.0) and [govuk-aws](https://github.com/alphagov/govuk-aws) (MIT). 株式会社ハヤテ便 is a fictional company.
