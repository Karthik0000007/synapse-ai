"""Evidence verification: `verify_evidence(raw, quote, window) -> Span | None`.

The model returns quotes, never offsets. `verify_evidence` finds where a quote is in the
stored text, or returns None when it is absent, ambiguous or too short to prove anything.
"""

import unicodedata

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from synapse.domain.spans import Span
from synapse.extraction.evidence import verify_evidence

RAW = "ＰｏｓｔｇｒｅＳＱＬを採用した㍿の設計判断と監査ログ。"


def whole(raw: str) -> Span:
    return Span(0, len(raw))


def find(raw: str, quote: str) -> str | None:
    """The stored text that the quote was matched to."""
    span = verify_evidence(raw, quote, whole(raw))
    return None if span is None else raw[span.start : span.end]


# ------------------------------------------------------------------ the basic rules


def test_normalised_quote_maps_to_raw_offsets() -> None:
    q = "PostgreSQLを採用した株式会社の設計判断"
    assert verify_evidence(RAW, q, Span(0, len(RAW))) == Span(0, 21)


def test_halfwidth_voiced_marks_compose() -> None:  # five characters become three
    assert verify_evidence("ｶﾞｰﾄﾞ設定", "ガード設定", Span(0, 7)) == Span(0, 7)


def test_invented_quote_is_rejected() -> None:
    assert verify_evidence(RAW, "MySQLを採用した株式会社の設計", Span(0, len(RAW))) is None


def test_ambiguous_quote_is_rejected() -> None:
    assert (
        verify_evidence("同じ理由による。同じ理由による。", "同じ理由による。", Span(0, 16)) is None
    )


# ------------------------------------------------------------------ exact matches


def test_exact_quote() -> None:
    raw = "Context. We chose PostgreSQL for the audit log. Done."
    assert find(raw, "We chose PostgreSQL") == "We chose PostgreSQL"


def test_exact_match_wins_over_a_normalised_one() -> None:
    raw = "ＰｏｓｔｇｒｅＳＱＬを採用。PostgreSQLを採用。"
    assert verify_evidence(raw, "PostgreSQLを採用", whole(raw)) == Span(14, 27)


def test_overlapping_occurrences_are_ambiguous() -> None:
    raw = "はいはいはいはい"  # "はいはいはい" is at 0 and at 2
    assert find(raw, "はいはいはい") is None


# ------------------------------------------------------------------ normalised matches


def test_two_normalised_matches_are_ambiguous() -> None:
    assert find("ＲＥＤＩＳを採用。ＲＥＤＩＳを採用。", "REDISを採用") is None


def test_combining_voiced_mark_composes() -> None:
    raw = "ガードを追加".replace("ガ", "カ\u3099")  # as macOS writes file names
    assert verify_evidence(raw, "ガードを追加", whole(raw)) == whole(raw)


def test_quote_is_normalised_too() -> None:
    raw = "株式会社の設計判断"
    assert verify_evidence(raw, "㍿の設計判断", whole(raw)) == whole(raw)


def test_letter_case_is_not_normalised() -> None:
    assert find("PostgreSQLを採用した", "postgresqlを採用した") is None


@pytest.mark.parametrize("quote", ["会社の設計判断", "株式会社の設計判断は株式"])
def test_match_may_not_cut_an_expanded_character(quote: str) -> None:
    """`㍿` is one stored character, so half of 株式会社 has no position in the text."""
    assert find("㍿の設計判断は㍿", quote) is None


# ------------------------------------------------------------------ whitespace


@pytest.mark.parametrize(
    ("raw", "quote"),
    [
        ("We chose PostgreSQL\nbecause of its", "We chose PostgreSQL because of its"),
        ("We chose  PostgreSQL\n  because", "We chose PostgreSQL because"),
        ("監査ログには\nPostgreSQLを採用した", "監査ログにはPostgreSQLを採用した"),
        ("PostgreSQL を採用した", "PostgreSQLを採用した"),
        ("PostgreSQLを採用した", "PostgreSQL を採用した"),
        ("監査ログ\u3000保存先", "監査ログ保存先"),
    ],
)
def test_layout_whitespace_does_not_matter(raw: str, quote: str) -> None:
    assert find(f"。{raw}。", quote) == raw


def test_missing_word_space_is_a_different_text() -> None:
    assert find("We chose Postgres for now", "We chosePostgres") is None


# ------------------------------------------------------------------ window


def test_match_outside_the_window_is_rejected() -> None:
    raw = "PostgreSQLを採用した。理由は運用の容易さである。"
    assert verify_evidence(raw, "理由は運用の容易さ", Span(0, 14)) is None


def test_match_crossing_the_window_edge_is_rejected() -> None:
    raw = "PostgreSQLを採用した。"
    assert verify_evidence(raw, "PostgreSQLを採用", Span(0, 12)) is None


def test_offsets_refer_to_raw_not_to_the_window() -> None:
    raw = "㍿🎉。ＰｏｓｔｇｒｅＳＱＬを採用した。"
    assert verify_evidence(raw, "PostgreSQLを採用", Span(3, len(raw))) == Span(3, 16)


def test_only_the_window_counts_for_ambiguity() -> None:
    raw = "同じ理由による。同じ理由による。"
    assert verify_evidence(raw, "同じ理由による。", Span(8, 16)) == Span(8, 16)


# ------------------------------------------------------------------ too short


@pytest.mark.parametrize("quote", ["", "採用", "採用した", "      ", "\u3000" * 6])
def test_short_or_blank_quotes_are_rejected(quote: str) -> None:
    raw = f"PostgreSQLを採用した。{quote}以上"
    assert verify_evidence(raw, quote, whole(raw)) is None


def test_five_characters_are_enough() -> None:
    assert find("監査ログの保存先", "監査ログの") == "監査ログの"


# ------------------------------------------------------------------ code points


def test_rare_kanji_and_emoji_do_not_shift_offsets() -> None:
    raw = "🎉𠮷野さんがＲＥＤＩＳを採用👨‍👩‍👧した。"
    assert find(raw, "REDISを採用") == "ＲＥＤＩＳを採用"
    assert find(raw, "𠮷野さんがREDIS") == "𠮷野さんがＲＥＤＩＳ"


# ------------------------------------------------------------------ properties


def _positions(text: str, part: str) -> list[int]:
    return [i for i in range(len(text)) if text.startswith(part, i)]


@given(st.lists(st.sampled_from("監査ログＡａA1１㍿①𠮷🎉。"), min_size=5, max_size=40), st.data())
def test_every_unique_slice_maps_back_to_itself(chars: list[str], data: st.DataObject) -> None:
    raw = "".join(chars)
    start = data.draw(st.integers(0, len(raw) - 5))
    end = data.draw(st.integers(start + 5, len(raw)))
    quote = unicodedata.normalize("NFKC", raw[start:end])
    assume(len(_positions(unicodedata.normalize("NFKC", raw), quote)) == 1)
    assert verify_evidence(raw, quote, whole(raw)) == Span(start, end)


_TRICKY = st.text(st.sampled_from("ｶﾊﾞﾟカハがは\u3099\u309a㍿Ａa。"), max_size=30)


@given(_TRICKY, _TRICKY, st.data())
def test_a_result_always_says_what_the_quote_says(
    raw: str, quote: str, data: st.DataObject
) -> None:
    if raw and data.draw(st.booleans()):  # otherwise nearly every quote is simply absent
        start = data.draw(st.integers(0, len(raw) - 1))
        quote = unicodedata.normalize("NFKC", raw[start:])
    window = Span(0, data.draw(st.integers(0, len(raw))))
    span = verify_evidence(raw, quote, window)
    if span is not None:
        assert window.start <= span.start < span.end <= window.end
        found = unicodedata.normalize("NFKC", raw[span.start : span.end])
        assert found == unicodedata.normalize("NFKC", quote)
