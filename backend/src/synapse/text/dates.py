"""Reads the one date in a passage, including Japanese eras (令和6年4月1日)."""

import re
import unicodedata
from datetime import date

_ERAS = {"令和": 2018, "平成": 1988, "昭和": 1925}  # year 1 of the era minus one
_MONTHS = {
    name: number
    for number, names in enumerate(
        ("jan january", "feb february", "mar march", "apr april", "may", "jun june",
         "jul july", "aug august", "sep sept september", "oct october", "nov november",
         "dec december"), start=1)
    for name in names.split()
}  # fmt: skip
_NUMERIC = re.compile(r"(?<!\d)(\d{4})([-/.])(\d{1,2})\2(\d{1,2})(?!\d)")
_JAPANESE = re.compile(
    r"(?:(令和|平成|昭和)\s*(\d{1,2}|元)|(?<!\d)(\d{4}))\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)
_DAY_FIRST = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
_MONTH_FIRST = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")


def parse_date(text: str) -> date | None:
    """The date in `text`, or None if there is none, or more than one distinct date."""
    text = unicodedata.normalize("NFKC", text)
    parts: list[tuple[int, int, int]] = []
    parts += [(int(m[1]), int(m[3]), int(m[4])) for m in _NUMERIC.finditer(text)]
    for m in _JAPANESE.finditer(text):
        year = int(m[3]) if m[3] else _ERAS[m[1]] + (1 if m[2] == "元" else int(m[2]))
        parts.append((year, int(m[4]), int(m[5])))
    for m in _DAY_FIRST.finditer(text):
        if month := _MONTHS.get(m[2].lower()):
            parts.append((int(m[3]), month, int(m[1])))
    for m in _MONTH_FIRST.finditer(text):
        if month := _MONTHS.get(m[1].lower()):
            parts.append((int(m[3]), month, int(m[2])))

    found: set[date] = set()
    for year, month, day in parts:
        try:
            found.add(date(year, month, day))
        except ValueError:  # 2024-13-45
            continue
    return found.pop() if len(found) == 1 else None
