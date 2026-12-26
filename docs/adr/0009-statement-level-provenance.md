# ADR-0009: Provenance belongs to each statement

- **Status:** Accepted
- **Date:** 2026-12-24

## Context
A document often says *what* was decided but not *why*. A model then writes a plausible reason. If that reason looks the same as a documented one, the record becomes false.

## Options
1. **One flag per decision** ("extracted by AI"). Simple, but documented and guessed sentences in the same decision look alike.
2. **A confidence score.** People read 0.9 as "90% true". A model's score does not mean that.
3. **Provenance per statement**, with evidence that the program verifies.

## Decision
Option 3.
- Each statement (context, rationale, constraint, consequence) is `explicit` or `inferred`. The interface always says 文書に明記 or AIによる推定.
- `explicit` needs a quote from the document. The model returns the quote, and `verify_evidence` finds its position. Models cannot count characters, so a position from a model is never used.
- **Matching is strict.** The words must occur exactly once. Only Unicode form (NFKC) and whitespace may differ. Many Markdown files wrap sentences over several lines, so any run of spaces and line breaks counts as one space. There is no fuzzy matching.
- A quote that is too short, missing or ambiguous is rejected. An `explicit` statement without a valid quote is dropped. It is not turned into an inferred one.
- **Each passage has a purpose.** `decision` states the decision. `reference` only says that it replaces another one, such as 「この決定はADR-0004を置き換える。」. The second kind is shown and labelled, but never counts as proof of what was decided. Before this distinction, that sentence was quoted as the proof, because it usually stands first. The evaluation of the graph revealed it.
- The database enforces the same rule: `explicit` without evidence is refused at commit, and `inferred` can never become `explicit`.
- An extracted decision waits for a reviewer. Only approved decisions are used in answers.

## Consequences
- Some true statements are lost because the model changed a word of the quote. We prefer that to a false quote.
- Verification proves that the passage exists. It does not prove that the passage supports the statement. The reviewer decides that.
- Offsets refer to the stored text, which is never normalised. `㍿` becomes four characters under NFKC, so a map leads back to the original positions.

## What would change our mind
- Reviewers often add a correct quote that was rejected. Then measure why before loosening anything.
