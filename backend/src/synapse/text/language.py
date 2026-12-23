"""Document language: 'ja', 'en' or 'mixed'.

Heuristic, measured on prose only (fenced code, inline code and URLs are removed):
- Japanese units = Japanese characters (kana, kanji) ÷ 2, roughly one word per two characters.
- English units = Latin words (after NFKC, so full-width Latin counts as Latin).
- share = Japanese units ÷ (Japanese units + English units).
  - share ≥ JA_MIN_SHARE gives 'ja'; share ≤ EN_MAX_SHARE gives 'en'; anything else is 'mixed'.
  - Text with no letters at all is 'en'.
"""

import re
import unicodedata
from typing import Literal

from synapse.text.markdown import parse_blocks

Language = Literal["ja", "en", "mixed"]

JA_MIN_SHARE = 0.6
EN_MAX_SHARE = 0.25
JA_CHARS_PER_UNIT = 2.0

_INLINE_CODE = re.compile(r"`[^`\n]+`")
_URL = re.compile(r"https?://\S+")
_LATIN_WORD = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")


def _is_japanese(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3040 <= cp <= 0x30FF  # hiragana, katakana
        or 0x31F0 <= cp <= 0x31FF  # katakana phonetic extensions
        or 0x3400 <= cp <= 0x4DBF  # CJK extension A
        or 0x4E00 <= cp <= 0x9FFF  # CJK unified ideographs
        or 0xF900 <= cp <= 0xFAFF  # CJK compatibility ideographs
        or 0x20000 <= cp <= 0x3134F  # CJK extensions B–G (𠮷)
        or ch in "々〆ヶ"
    )


def _prose(text: str) -> str:
    parts = [text[b.start : b.end] for b in parse_blocks(text) if b.kind != "code"]
    prose = "\n".join(parts)
    prose = _INLINE_CODE.sub(" ", prose)
    return _URL.sub(" ", prose)


def detect_language(text: str) -> Language:
    prose = unicodedata.normalize("NFKC", _prose(text))  # for counting only, never stored
    ja_units = sum(1 for ch in prose if _is_japanese(ch)) / JA_CHARS_PER_UNIT
    en_units = len(_LATIN_WORD.findall(prose))
    total = ja_units + en_units
    if total == 0:
        return "en"
    share = ja_units / total
    if share >= JA_MIN_SHARE:
        return "ja"
    if share <= EN_MAX_SHARE:
        return "en"
    return "mixed"
