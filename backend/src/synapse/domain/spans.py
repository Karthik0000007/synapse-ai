"""A half-open range of characters `[start, end)` in stored text.

Offsets count Unicode code points of the unnormalised `raw_content`, never of a normalised
copy and never UTF-16 units.
"""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Span:
    start: int
    end: int

    def __post_init__(self) -> None:
        if not 0 <= self.start <= self.end:
            raise ValueError(f"invalid span [{self.start}, {self.end})")

    def __len__(self) -> int:
        return self.end - self.start
