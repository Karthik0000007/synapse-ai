"""A small, offset-exact Markdown block parser.

Only what chunking and language detection need: ATX headings, fenced code blocks and
paragraphs (everything else). Each block is a span `[start, end)` of the input. Blank lines
separate blocks and belong to none. Setext headings, lists and quotes are paragraphs.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

BlockKind = Literal["heading", "code", "paragraph"]

_ATX = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_FENCE_CLOSE = re.compile(r"^ {0,3}(`{3,}|~{3,})[ \t]*$")


@dataclass(frozen=True, slots=True)
class Block:
    kind: BlockKind
    start: int
    end: int
    level: int = 0  # headings only
    title: str = ""  # headings only


def _lines(text: str) -> Iterator[tuple[int, str]]:
    """(offset, line) with the newline removed. Only \\n ends a line (CRLF is gone by now)."""
    offset = 0
    for line in text.split("\n"):
        yield offset, line
        offset += len(line) + 1


def parse_blocks(text: str) -> list[Block]:
    blocks: list[Block] = []
    lines = list(_lines(text))
    i = 0
    para_start: int | None = None
    para_end = 0

    def close_paragraph() -> None:
        nonlocal para_start
        if para_start is not None:
            blocks.append(Block("paragraph", para_start, para_end))
            para_start = None

    while i < len(lines):
        offset, line = lines[i]
        if not line.strip():
            close_paragraph()
            i += 1
            continue

        fence = _FENCE_OPEN.match(line)
        if fence:
            close_paragraph()
            marker = fence.group(1)
            j = i + 1
            while j < len(lines):
                close = _FENCE_CLOSE.match(lines[j][1])
                if close and close.group(1)[0] == marker[0] and len(close.group(1)) >= len(marker):
                    break
                j += 1
            last = min(j, len(lines) - 1)  # an unclosed fence runs to the end of the text
            end = lines[last][0] + len(lines[last][1])
            blocks.append(Block("code", offset, end))
            i = last + 1
            continue

        heading = _ATX.match(line)
        if heading:
            close_paragraph()
            title = (heading.group(2) or "").strip()
            blocks.append(
                Block("heading", offset, offset + len(line), len(heading.group(1)), title)
            )
            i += 1
            continue

        if para_start is None:
            para_start = offset
        para_end = offset + len(line)
        i += 1

    close_paragraph()
    return blocks


_FRONT_MATTER = re.compile(r"\A---\n(.*?)\n(?:---|\.\.\.)\n", re.S)
_FM_TITLE = re.compile(r"""^title:\s*(?:'((?:[^']|'')*)'|"((?:[^"\\]|\\.)*)"|(.+?))\s*$""", re.M)


def document_title(text: str, fallback: str) -> str:
    """The front-matter `title:`, else the first heading, else `fallback`."""
    fm = _FRONT_MATTER.match(text.replace("\r\n", "\n"))
    if fm:
        m = _FM_TITLE.search(fm.group(1))
        if m:
            single, double, bare = m.groups()
            title = single.replace("''", "'") if single is not None else (double or bare or "")
            if title.strip():
                return title.strip()
    for block in parse_blocks(text):
        if block.kind == "heading" and block.title:
            return block.title
    return fallback
