"""Search terms for BM25: Sudachi tokens, normalised, minus particles and light verbs.

One function serves documents and queries, so a query term matches a document term exactly
when Sudachi normalises both to the same form (full-width Latin, half-width kana, ㍿ …).
Offsets in `TermSpan` are code-point offsets into the text given; the text is never stored
in normalised form (PLAN.md §4, item 1).
"""

import threading
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache

from sudachipy import Dictionary, SplitMode, Tokenizer

# Parts of speech (first level) that carry no search value.
DROPPED_POS = frozenset({"助詞", "助動詞", "補助記号", "空白"})
# Light verbs, by normalised form: する, ある, いる, なる.
LIGHT_VERBS = frozenset({"為る", "有る", "居る", "成る"})

# Sudachi rejects very long inputs. Text is tokenised line by line, and lines longer than
# this are cut at the last whitespace or punctuation before the limit.
MAX_PIECE_CHARS = 4096
_SOFT_BREAKS = " \t　。、．，.,!?！？;；"


@dataclass(frozen=True, slots=True)
class TermSpan:
    start: int
    end: int  # may equal start: Sudachi can emit tokens with an empty surface (㍿ → 株式, 会社)
    term: str


@lru_cache(maxsize=1)
def _dictionary() -> Dictionary:
    return Dictionary()


_local = threading.local()


def _tokenizer() -> Tokenizer:
    tokenizer: Tokenizer | None = getattr(_local, "tokenizer", None)
    if tokenizer is None:
        # `.tokenizer()` replaces the deprecated `.create()`. Its default mode is C, so A is
        # passed explicitly.
        tokenizer = _dictionary().tokenizer(SplitMode.A)
        _local.tokenizer = tokenizer
    return tokenizer


def _pieces(text: str) -> Iterator[tuple[int, str]]:
    """Yield (offset, piece) with no newline inside and at most MAX_PIECE_CHARS each."""
    offset = 0
    for line in text.split("\n"):
        start = 0
        while len(line) - start > MAX_PIECE_CHARS:
            window = line[start : start + MAX_PIECE_CHARS]
            cut = max(window.rfind(ch) for ch in _SOFT_BREAKS)
            cut = cut + 1 if cut > 0 else MAX_PIECE_CHARS
            yield offset + start, line[start : start + cut]
            start += cut
        yield offset + start, line[start:]
        offset += len(line) + 1


def term_spans(text: str) -> list[TermSpan]:
    tokenizer = _tokenizer()
    spans: list[TermSpan] = []
    for offset, piece in _pieces(text):
        if not piece.strip():
            continue
        for m in tokenizer.tokenize(piece):
            if m.part_of_speech()[0] in DROPPED_POS:
                continue
            normalized = m.normalized_form()
            if normalized in LIGHT_VERBS:
                continue
            term = normalized.lower()
            # Filter on the term, never on the surface: ㍿'s second token has an empty surface.
            if not term.strip():
                continue
            spans.append(TermSpan(offset + m.begin(), offset + m.end(), term))
    return spans


def search_terms(text: str) -> list[str]:
    """The BM25 terms of `text`, in order, with repeats (term frequency matters)."""
    return [span.term for span in term_spans(text)]
