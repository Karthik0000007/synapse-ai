"""Normalised text that remembers where every character came from.

NFKC changes the length of a text (`㍿` becomes four characters, `ｶﾞ` becomes one), so a
position in normalised text means nothing in the stored text. `NormalizedText` keeps, for
each boundary between normalised characters, the matching boundary in the raw text, or
nothing when that boundary falls inside a character that was expanded.

Whitespace is layout, not wording. A run of spaces and line breaks becomes one space, and it
disappears next to a Japanese character, because Japanese has no word spaces: writers and
models add or drop them freely (`PostgreSQL を採用`, `PostgreSQLを採用`), and hard-wrapped
documents break lines inside sentences.
"""

import unicodedata
from dataclasses import dataclass

# Combining marks and the half-width voiced marks, which only compose with the character
# before them. A base character and its marks are normalised together.
_HALFWIDTH_MARKS = "\uff9e\uff9f"


def _attaches(ch: str) -> bool:
    return ch in _HALFWIDTH_MARKS or unicodedata.combining(ch) != 0


def _is_japanese(ch: str) -> bool:
    """Kana, kanji and Japanese punctuation: characters written without word spaces."""
    code = ord(ch)
    return (
        0x3001 <= code <= 0x30FF  # punctuation, hiragana, katakana
        or 0x31F0 <= code <= 0x31FF
        or 0x3400 <= code <= 0x4DBF
        or 0x4E00 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0x20000 <= code <= 0x3FFFF
    )


@dataclass(frozen=True, slots=True)
class NormalizedText:
    text: str
    # starts[i]: raw offset where the match must start if it starts at text[i].
    # ends[i]: raw offset where the match must end if it ends just before text[i].
    # None means the position is inside an expanded character.
    starts: tuple[int | None, ...]
    ends: tuple[int | None, ...]


def normalize(raw: str) -> NormalizedText:
    # 1. NFKC, one base character with its marks at a time: (normalised, raw start, raw end).
    pieces: list[tuple[str, int, int]] = []
    i = 0
    while i < len(raw):
        j = i + 1
        while j < len(raw) and _attaches(raw[j]):
            j += 1
        pieces.append((unicodedata.normalize("NFKC", raw[i:j]), i, j))
        i = j

    # 2. Collapse whitespace runs, and drop the ones that touch Japanese text.
    kept: list[tuple[str, int, int]] = []
    space: tuple[int, int] | None = None
    for text, start, end in pieces:
        if not text.strip():
            space = (space[0] if space else start, end)
            continue
        if space:
            before = kept[-1][0][-1] if kept else ""
            if before and not _is_japanese(before) and not _is_japanese(text[0]):
                kept.append((" ", *space))
            space = None
        kept.append((text, start, end))

    # 3. Join, recording the raw boundary on both sides of every piece.
    size = sum(len(text) for text, _, _ in kept)
    starts: list[int | None] = [None] * (size + 1)
    ends: list[int | None] = [None] * (size + 1)
    position = 0
    for text, start, end in kept:
        starts[position] = start
        position += len(text)
        ends[position] = end
    return NormalizedText("".join(text for text, _, _ in kept), tuple(starts), tuple(ends))
