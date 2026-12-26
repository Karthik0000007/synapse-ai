# Changelog

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [1.0.0] - Unreleased

### Added
- **Import** of Markdown, and of files, issues and pull requests from GitHub. Repeated and interrupted imports create no duplicates. Webhooks start an import.
- **Extraction** of decisions with PLaMo, Sakura AI Engine or a local Ollama model. Every quote is verified against the stored text.
- **Review**: approve, reject, edit, and record that one decision replaced another, with history and audit log.
- **Search**: BM25 over Sudachi terms, optional embeddings, rank fusion and graph expansion.
- **Answers** with checked citations, a label for documented and inferred statements, and abstention when evidence is missing.
- **Web interface** in Japanese and English: dashboard, questions, explorer, graph, review, documents and audit log.
- **Isolation** of organisations and restricted documents with PostgreSQL row-level security.
- **Deletion** of documents with everything derived from them, retention periods, and deletions that survive a restore.
- **Operation**: production stack with HTTPS, backup and restore check, metrics, traces, alerts and a runbook.
- **Evaluation** with 120 draft questions, extraction and load tests.
- A synthetic company with 60 documents, for demos and tests.

### Known limits
- The benchmark questions and the Japanese texts have not been checked by a person.
- PLaMo and Sakura were tested only against simulated replies.
- No outside security review and no legal assessment.
