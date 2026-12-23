"""Search terms and language detection (PLAN.md Task 3)."""

import pytest

from synapse.text.language import detect_language
from synapse.text.terms import search_terms, term_spans


def test_fullwidth_and_halfwidth_match() -> None:
    assert "postgresql" in search_terms("ＰｏｓｔｇｒｅＳＱＬを採用した")
    assert "postgresql" in search_terms("PostgreSQLを採用した")


def test_company_ligature_expands() -> None:
    # Sudachi splits ㍿ into 株式 + 会社; the second token has an EMPTY surface.
    assert {"株式", "会社"} <= set(search_terms("㍿"))


def test_particles_are_dropped() -> None:
    assert "を" not in search_terms("監査ログを保存する")


def test_halfwidth_kana_normalised() -> None:
    assert "ガード" in search_terms("ｶﾞｰﾄﾞ設定")
    assert search_terms("ｶﾞｰﾄﾞ設定") == search_terms("ガード設定")


def test_auxiliaries_symbols_and_light_verbs_dropped() -> None:
    terms = search_terms("監査ログを保存した。設定する、変更がある、ここにいる、問題になる")
    for dropped in ("を", "た", "。", "、", "為る", "有る", "居る", "成る"):
        assert dropped not in terms
    assert {"監査", "ログ", "保存", "設定", "変更", "問題"} <= set(terms)


def test_english_terms_case_insensitive() -> None:
    assert search_terms("We chose PostgreSQL") == search_terms("we chose postgresql")
    assert "postgresql" in search_terms("We chose PostgreSQL")


def test_sudachi_maps_some_english_loanwords_to_katakana() -> None:
    # Observed with sudachidict-core 20261015: the normalised form of some English words is
    # katakana. Queries and documents go through the same function, so matching is consistent,
    # and "log" also matches "ログ". Pinned here so that a dictionary upgrade that changes
    # this is noticed (it changes BM25 results).
    assert search_terms("audit log") == ["audit", "ログ"]
    assert set(search_terms("ログ")) == set(search_terms("log"))


def test_empty_and_whitespace() -> None:
    assert search_terms("") == []
    assert search_terms("  \n\t ") == []


def test_query_and_document_share_one_function() -> None:
    doc = "## 判断根拠\n\n監査ログの保存にＰｏｓｔｇｒｅＳＱＬを採用した。"
    query = "監査ログ postgresql"
    assert set(search_terms(query)) <= set(search_terms(doc))


def test_term_spans_point_into_input() -> None:
    text = "前文😀。ＰｏｓｔｇｒｅＳＱＬを採用した"
    for span in term_spans(text):
        assert 0 <= span.start <= span.end <= len(text)
    pg = next(s for s in term_spans(text) if s.term == "postgresql")
    assert text[pg.start : pg.end] == "ＰｏｓｔｇｒｅＳＱＬ"


def test_long_input_is_tokenised_in_pieces() -> None:
    # Sudachi rejects very long single inputs; the function must not.
    text = ("監査ログを保存する。" * 3000) + "\n" + ("audit " * 5000)
    terms = search_terms(text)
    assert terms.count("監査") == 3000
    assert terms.count("audit") == 5000


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("PostgreSQLを採用した。監査ログは5年間保存する。", "ja"),
        ("ＰｏｓｔｇｒｅＳＱＬを採用した㍿の設計判断", "ja"),
        ("We chose PostgreSQL for the audit log because it is durable.", "en"),
        (
            "監査ログの保存先としてPostgreSQLを採用した。理由は運用経験である。\n\n"
            "We chose PostgreSQL for the audit log. The reason is operational experience.",
            "mixed",
        ),
        # Code is ignored, so an English code block does not make a Japanese ADR mixed.
        (
            "監査ログの保存先を決定した。\n\n```python\n"
            "def store_audit_log(entry: AuditEntry) -> None:\n"
            "    session.add(entry)\n    session.commit()\n```\n",
            "ja",
        ),
        ("", "en"),
    ],
)
def test_detect_language(text: str, expected: str) -> None:
    assert detect_language(text) == expected
