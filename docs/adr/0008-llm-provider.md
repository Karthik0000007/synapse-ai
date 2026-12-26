# ADR-0008: LLM provider and data rule

- **Status:** Accepted for the interface and the data rule. The default provider is still open: no provider has been compared on extraction quality yet.
- **Date:** 2026-12-24

## Context
Extraction sends whole source documents to a language model. Some providers train on what they receive, which must never happen to an organisation that has not agreed to it. Synapse also needs Japanese and English, structured output, and a way to run without a paid account.

## Options
| Provider | Trains on inputs | JSON Schema output | Notes |
|---|---|---|---|
| **PLaMo 3.1 Prime** (Preferred Networks) | Free plan: yes. Standard: no | Yes. Strict mode supports "limited" features, not listed | 262,144-token context. Free: 20 requests/minute. The Free plan forbids entering personal information |
| **Sakura AI Engine** (Sakura Internet) | No, and inputs are not stored | Not listed in the API reference | Processed in Japan. 3,000 free chat requests a month |
| **Ollama** (local) | No, text stays on the machine | Yes | Quality is limited by local hardware |

Facts were read from the providers' documentation on 24 December 2026.

## Decision
1. **One interface, three adapters.** `LLMClient.structured` returns a validated object. Retries, repair, prompt layout and the data rule exist once, in `llm/chat.py`. Changing provider changes `.env` only.
2. **The data rule is enforced in the client.** A provider that trains on inputs is refused before any connection opens, unless `organizations.allow_training_providers` is true. PLaMo's plan defaults to `free`, so a forgotten setting fails closed.
3. **No provider by default.** With `SYNAPSE_LLM_PROVIDER=none`, documents are imported and nothing is sent anywhere.
4. **We validate every reply.** Schemas use a small common subset, and Pydantic checks the result whatever the provider promises. Sakura receives the schema in the prompt.
5. **Ollama uses its native API.** Its OpenAI-compatible endpoint cannot set the context length. The default is 4k tokens on small GPUs, and a longer prompt can be cut without an error, so the model would extract from half a document. Requests that might not fit are refused before sending. Ollama's `cloud` models are refused because the text would leave the machine.

## Consequences
- Source text and instructions never share a message. Source text sits between random markers, which makes injection harder but does not prevent it. The real protection is that the model has no tools, cannot reach the database (an import-linter contract), and its quotes are verified afterwards.
- Errors carry a code only. Provider error bodies and Pydantic messages can quote the source text, so neither is logged or chained.
- Redaction removes emails and GitHub handles, but **not names written in prose**. PLaMo's Free plan must therefore only receive documents that have been checked for names.
- The reply cache contains model output. It is off by default, git-ignored, and refused for organisations that do not allow training.
- The token estimate is a guess that aims high. Some documents that would fit are split or refused.

## What would change our mind
- An evaluation on our own documents shows that one provider extracts clearly better. That result will set the default.
- PLaMo's daily and token limits, which start on 1 February 2027, are too low for a full import.
- Sakura documents `response_format`: the schema can then move out of the prompt.
