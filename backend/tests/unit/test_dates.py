from datetime import date

import pytest

from synapse.text.dates import parse_date


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("日付: 2023-02-14", date(2023, 2, 14)),
        ("２０２３年２月１４日に決定", date(2023, 2, 14)),
        ("令和5年11月6日", date(2023, 11, 6)),
        ("令和元年5月1日", date(2019, 5, 1)),
        ("平成31年4月30日", date(2019, 4, 30)),
        ("2024/3/4 and 2024-03-04", date(2024, 3, 4)),
        ("Decided on 14 May 2024", date(2024, 5, 14)),
        ("May 14th, 2024", date(2024, 5, 14)),
        ("2023-02-14 から 2023-03-01 まで", None),
        ("2024-13-45", None),
        ("version 10.2.2024", None),
        ("no date", None),
    ],
)
def test_parse_date(text: str, expected: date | None) -> None:
    assert parse_date(text) == expected
