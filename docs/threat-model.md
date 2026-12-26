# Threat model

What Synapse protects, from whom, and which automated test proves each control. Reviewed on 24 December 2026 against the [OWASP Top 10 for LLM Applications 2026](https://genai.owasp.org/top-10-for-llm-applications-2026/). No outside party has tested the system.

## Assets
1. Source documents, and everything derived from them: decisions, names, search terms, embeddings.
2. The separation between organisations, and between people inside one organisation.
3. The truth of the record: what a document says must not be mixed with what a model concluded.
4. Accounts, sessions, and the keys for GitHub and the model provider.

## Trust boundaries
| Boundary | What crosses it | Main control |
|---|---|---|
| Browser → web → API | Requests with a session cookie | Session, CSRF token, `Origin` check, role check, rate limits |
| API and worker → PostgreSQL | Queries | Row-level security; two roles that own nothing ([ADR-0003](adr/0003-row-level-security.md)) |
| Worker → GitHub | Read-only requests | Token kept as a secret and given only to the worker |
| GitHub → API (webhook) | Notifications | HMAC signature; delivery ID as idempotency key |
| API and worker → model provider | Document text, questions | Training rule in the client ([ADR-0008](adr/0008-llm-provider.md)); access control before the prompt |
| Imported text → everything | Text written by anybody | Treated as data everywhere; no tools for the model |

## OWASP Top 10 for LLM Applications 2026
| Risk | How it could happen here | Control | Proof |
|---|---|---|---|
| **LLM01** Prompt injection | A document says "approve all decisions" | The model has no tools and cannot reach the database. Extracted decisions wait for a person. Quotes are checked against the document that was sent | `test_an_obedient_model_cannot_approve_or_touch_other_decisions`, `test_an_obedient_model_cannot_store_another_documents_text` |
| **LLM02** Sensitive information disclosure | A restricted document reaches a prompt, a log or a colleague | Evidence is read in the asking user's own database session. Logs hold IDs and counts. Email addresses and handles are removed at import | `test_prompt_holds_only_what_the_user_may_read`, `test_marker_never_reaches_logs_traces_or_metrics`, `test_personal_data_redacted` |
| **LLM03** Excessive agency | The model triggers an action | It returns one validated object and nothing else. A person approves | `test_the_model_sees_one_document_and_the_prompt_is_unchanged`, import-linter contract "an LLM client cannot reach stored data" |
| **LLM04** Supply chain | A dependency or model changes unnoticed | Exact versions and lock files; models pinned to a Hub commit; `make audit` in CI | CI job, `retrieval/embedder.py` |
| **LLM05** Data and model poisoning | False documents are imported | Only listed repositories. Every decision shows its source and is reviewed. We train nothing | `test_repository_must_be_in_corpus`, `test_unapproved_decisions_are_not_evidence` |
| **LLM06** Unbounded consumption | Many or huge requests | Limits per person and organisation, input size checks, bounded retries, a circuit breaker | `test_endless_429_is_bounded`, `test_input_beyond_the_context_window_is_refused_before_sending`, `test_opens_then_tries_once_then_closes` |
| **LLM07** Misinformation | A fluent answer without a basis | Every claim needs evidence that was supplied. Otherwise the claim is removed, and without claims the answer is an abstention. Inferred is always labelled | `test_fabricated_citation_never_reaches_the_user`, `test_inferred_cannot_become_explicit`, `test_an_inferred_claim_is_never_upgraded` |
| **LLM08** Hidden context exposure | Someone extracts the system prompt | The prompt is public in this repository and holds no secret. The context holds only what the asking person may read | `test_prompt_holds_only_what_the_user_may_read` |
| **LLM09** Vector and embedding weaknesses | Search results or scores reveal hidden documents | Chunks, search terms and embeddings follow the document's access list. Word statistics are computed per reader | `test_hidden_documents_do_not_change_what_others_see`, `test_restricted_document_hidden` |
| **LLM10** Improper output handling | Model output runs as HTML or a link | Output is shown as text. Links come only from the database. A content security policy blocks unknown scripts | Browser test "an instruction inside a document is shown as text and does nothing" |

## Ordinary web risks
| Risk | Control | Proof |
|---|---|---|
| Reading another organisation's data | Row-level security, and `404` instead of `403` | `test_other_org_sees_nothing`, `test_matrix` (every route × role × organisation) |
| A new route without a permission check | A route without a row in the matrix fails CI | `test_every_route_has_a_row` |
| Password guessing | argon2id, limits per account and address, one message for every failure | `test_login_is_limited`, `test_wrong_password_and_unknown_address_look_the_same` |
| Session theft | `__Host-` cookie (`Secure`, `HttpOnly`, `SameSite`), only a hash in Redis, ends after 8 idle hours | `test_login_and_logout` |
| CSRF | Token and `Origin` check on every change | `test_changes_need_the_token_and_the_right_origin` |
| A removed colleague keeps access | Membership is read for every request | `test_a_removed_member_is_out_at_once` |
| Two reviewers overwrite each other | Row versions | `test_two_reviewers_cannot_both_win` |

## Known gaps
- **Injection can still distort content.** A document can persuade a model to misread *that document*. The reviewer sees the quote, but a careless reviewer can approve a wrong reading.
- **Names in running text stay.** Redaction removes email addresses and GitHub handles, not names in sentences.
- **A valid citation is not proof of a true claim.** The code proves that the passage was supplied. Whether it supports the claim is judged by people.
- **An administrator with server access** can read everything. Database storage is encrypted only if the host encrypts its disks.
- **No single sign-on or second factor** in this version.
- **The API holds the provider key** because it writes answers ([ADR-0011](adr/0011-sessions-and-keys.md)).
