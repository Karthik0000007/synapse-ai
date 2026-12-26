"""Finds a quote from a model in the stored text, or rejects it.

Language models cannot count characters, so they return quotes and this code returns the
position. A quote counts only if its words are in the text exactly once. There is no fuzzy
matching: only Unicode form (NFKC) and whitespace may differ.

What this proves: the passage exists in the document. It does not prove that the passage
supports the statement. A reviewer decides that.
"""

from synapse.domain.spans import Span
from synapse.text.offsets import normalize

MIN_QUOTE_CHARS = 5  # shorter fragments occur by chance and prove nothing


def _find_all(text: str, part: str) -> list[int]:
    """Every start position, overlapping ones included."""
    positions: list[int] = []
    at = text.find(part)
    while at != -1:
        positions.append(at)
        at = text.find(part, at + 1)
    return positions


def verify_evidence(raw: str, quote: str, window: Span) -> Span | None:
    """The only place inside `window` where `raw` says `quote`, as offsets into `raw`.

    None if the quote is absent, occurs more than once, is shorter than MIN_QUOTE_CHARS, or
    would begin or end inside a character such as `㍿`.
    """
    quote = quote.strip()
    if len(quote) < MIN_QUOTE_CHARS:
        return None
    section = raw[window.start : window.end]

    exact = _find_all(section, quote)
    if exact:
        if len(exact) > 1:
            return None
        start = window.start + exact[0]
        return Span(start, start + len(quote))

    haystack = normalize(section)
    needle = normalize(quote).text
    found = _find_all(haystack.text, needle) if needle else []
    if len(found) != 1:
        return None
    first, last = haystack.starts[found[0]], haystack.ends[found[0] + len(needle)]
    if first is None or last is None:
        return None
    return Span(window.start + first, window.start + last)
