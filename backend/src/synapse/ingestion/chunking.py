"""Markdown chunking for retrieval.

Guarantees:
- Every chunk is an exact slice: `raw[c.start_offset:c.end_offset] == c.content`.
  Offsets refer to the stored, unnormalised text.
- A chunk never crosses a heading. `heading_path` is the heading trail, e.g. "A > B".
- A fenced code block is never split unless it alone exceeds `max_terms`.
- A chunk holds at most `max_terms` search terms, counted with `search_terms` (the same
  terms BM25 indexes). Consecutive chunks of one section share up to `overlap_terms` terms.

Method: a section is cut into units (a heading; a sentence of prose; a whole code block).
Oversized units are cut further at line ends, then between terms. Units are packed greedily.
The next chunk starts at the earliest unit boundary that keeps the overlap within
`overlap_terms`.
"""

from dataclasses import dataclass

from synapse.text.markdown import Block, parse_blocks
from synapse.text.terms import term_spans

SENTENCE_END = "。．！？!?"
CLOSERS = "」』）)】〕\"'”’"


@dataclass(frozen=True, slots=True)
class Chunk:
    ordinal: int
    heading_path: str
    start_offset: int
    end_offset: int
    content: str


@dataclass(frozen=True, slots=True)
class _Unit:
    start: int
    end: int
    terms: int


def _trimmed(raw: str, start: int, end: int) -> tuple[int, int] | None:
    """The span without surrounding whitespace, or None if nothing visible is left."""
    while start < end and raw[start].isspace():
        start += 1
    while end > start and raw[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def _count(raw: str, start: int, end: int) -> int:
    return len(term_spans(raw[start:end]))


def _sentence_spans(raw: str, start: int, end: int) -> list[tuple[int, int]]:
    """Cut [start, end) after 。．！？!? (plus closing brackets), after '. ' and at newlines."""
    cuts: list[int] = []
    i = start
    while i < end:
        ch = raw[i]
        if ch in SENTENCE_END:
            j = i + 1
            while j < end and raw[j] in CLOSERS:
                j += 1
            cuts.append(j)
            i = j
            continue
        if (ch == "." and (i + 1 == end or raw[i + 1].isspace())) or ch == "\n":
            cuts.append(i + 1)
        i += 1
    spans: list[tuple[int, int]] = []
    prev = start
    for cut in [*cuts, end]:
        piece = _trimmed(raw, prev, cut)
        if piece:
            spans.append(piece)
        prev = cut
    return spans


def _line_spans(raw: str, start: int, end: int) -> list[tuple[int, int]]:
    spans: list[tuple[int, int]] = []
    prev = start
    while prev < end:
        nl = raw.find("\n", prev, end)
        cut = end if nl == -1 else nl + 1
        piece = _trimmed(raw, prev, cut)
        if piece:
            spans.append(piece)
        prev = cut
    return spans


def _split_by_terms(raw: str, start: int, end: int, max_terms: int) -> list[_Unit]:
    """Cut a span with no other boundary into pieces of at most `max_terms` terms."""
    units: list[_Unit] = []
    while start < end:
        spans = term_spans(raw[start:end])
        if len(spans) <= max_terms:
            units.append(_Unit(start, end, len(spans)))
            break
        # Cut at the start of a term. Re-tokenising a piece can change the count slightly
        # (context matters), so take the largest cut whose piece really fits.
        chosen: tuple[int, int] | None = None
        for k in range(max_terms, 0, -1):
            cut = start + spans[k].start
            if cut <= start:
                continue
            n = _count(raw, start, cut)
            if n <= max_terms:
                chosen = (cut, n)
                break
        if chosen is None:  # pathological: force progress by one character
            chosen = (start + 1, _count(raw, start, start + 1))
        cut, n = chosen
        units.append(_Unit(start, cut, n))
        start = cut
    return units


def _fit(raw: str, spans: list[tuple[int, int]], max_terms: int) -> list[_Unit]:
    units: list[_Unit] = []
    for s, e in spans:
        n = _count(raw, s, e)
        units.extend([_Unit(s, e, n)] if n <= max_terms else _split_by_terms(raw, s, e, max_terms))
    return units


def _units(raw: str, block: Block, max_terms: int) -> list[_Unit]:
    if block.kind == "paragraph":
        return _fit(raw, _sentence_spans(raw, block.start, block.end), max_terms)
    span = _trimmed(raw, block.start, block.end)
    if span is None:
        return []
    n = _count(raw, *span)
    if n <= max_terms:
        return [_Unit(*span, n)]  # headings, and code blocks that fit, stay whole
    return _fit(raw, _line_spans(raw, *span), max_terms)


def _pack(units: list[_Unit], max_terms: int, overlap_terms: int) -> list[list[_Unit]]:
    groups: list[list[_Unit]] = []
    current: list[_Unit] = []
    total = 0
    for unit in units:
        if current and total + unit.terms > max_terms:
            groups.append(current)
            # Overlap: trailing units of the finished chunk, never all of it.
            overlap: list[_Unit] = []
            overlap_total = 0
            for u in reversed(current[1:]):
                if overlap_total + u.terms > overlap_terms:
                    break
                overlap.insert(0, u)
                overlap_total += u.terms
            while overlap and overlap_total + unit.terms > max_terms:
                overlap_total -= overlap.pop(0).terms
            if overlap_total == 0:
                overlap, overlap_total = [], 0
            current, total = overlap, overlap_total
        current.append(unit)
        total += unit.terms
    if current:
        groups.append(current)
    return groups


def chunk_markdown(raw: str, max_terms: int = 350, overlap_terms: int = 50) -> list[Chunk]:
    if max_terms < 1 or not 0 <= overlap_terms < max_terms:
        raise ValueError("need max_terms >= 1 and 0 <= overlap_terms < max_terms")

    # Split into sections at each heading, tracking the heading trail.
    sections: list[tuple[str, list[Block]]] = []
    trail: list[tuple[int, str]] = []
    current: list[Block] = []
    path = ""
    for block in parse_blocks(raw):
        if block.kind == "heading":
            if current:
                sections.append((path, current))
            trail = [(lvl, t) for lvl, t in trail if lvl < block.level] + [
                (block.level, block.title)
            ]
            path = " > ".join(t for _, t in trail)
            current = [block]
        else:
            current.append(block)
    if current:
        sections.append((path, current))

    chunks: list[Chunk] = []
    for heading_path, blocks in sections:
        units = [u for b in blocks for u in _units(raw, b, max_terms)]
        for group in _pack(units, max_terms, overlap_terms):
            start, end = group[0].start, group[-1].end
            chunks.append(Chunk(len(chunks), heading_path, start, end, raw[start:end]))
    return chunks
