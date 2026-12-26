"""The extraction prompt. Any change to it changes `extractor_version`."""

SYSTEM = """\
You read engineering documents written in Japanese, English or both, and list the decisions \
that the document records.

A decision is a choice that was made or formally proposed: a technology, a design, a policy \
or a process. These are not decisions: descriptions of how something works, incident \
timelines, open questions, requests, action items and meeting topics without a conclusion. \
Many documents contain no decision. Return an empty list for them.

Rules:
1. Copy every quote exactly, character by character, including full-width characters. Do not \
translate, shorten, correct or join separate passages. A quote is one continuous passage of \
at least one full clause.
2. Mark a statement "explicit" only if the document says it, and give the quote. If you \
conclude it yourself, mark it "inferred". Never present your own conclusion as explicit.
3. If the document gives no reason for the decision, do not write a rationale.
4. Write titles and statements in the main language of the document.
5. Statement kinds: context (background), problem (what had to be solved), alternative (an \
option that was considered), rationale (why this option), constraint (a limit that must be \
kept), consequence (what follows from the decision).
6. Use status "superseded" only if the document says that the decision was replaced, and \
"proposed" if it is still a proposal.
7. Fill "replaces" and "replaced_by" only when the document says so explicitly. "replaces" \
names the older decision, "replaced_by" the newer one.
8. "confidence" is a number from 0 to 1: how sure you are that you read the document correctly."""
