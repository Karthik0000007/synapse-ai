"""Markdown chunking (PLAN.md Task 3). Every chunk is an exact slice of the stored text."""

import itertools

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from synapse.ingestion.chunking import chunk_markdown
from synapse.text.terms import search_terms

# ------------------------------------------------------------------ strategy

_WORDS = st.sampled_from(
    [
        "監査ログ", "を", "採用した", "ＰｏｓｔｇｒｅＳＱＬ", "PostgreSQL", "㍿", "ｶﾞｰﾄﾞ", "設定",
        "😀", "𠮷野家", "decision", "the", "audit", "log", "。", ".", "、", "!", "？", " ", "  ",
        "\t", "👨‍👩‍👧", "é", "ﾊﾟﾌﾞﾘｯｸ", "1,000", "`code`", "**bold**", "[link](https://x.y)",
    ]
)  # fmt: skip
_line = st.lists(_WORDS, min_size=1, max_size=25).map("".join)
_heading = st.tuples(st.integers(1, 6), _line).map(lambda t: "#" * t[0] + " " + t[1])
_fence = st.tuples(st.sampled_from(["```", "~~~", "````"]), st.lists(_line, max_size=8)).map(
    lambda t: "\n".join([t[0] + "python", *t[1], t[0]])
)
_unclosed_fence = st.lists(_line, max_size=4).map(lambda ls: "\n".join(["```", *ls]))
_paragraph = st.lists(_line, min_size=1, max_size=6).map("\n".join)
_block = st.one_of(_heading, _paragraph, _paragraph, _fence, st.just(""), st.just("---"))


@st.composite
def markdown_text(draw: st.DrawFn) -> str:
    blocks = draw(st.lists(_block, max_size=25))
    if draw(st.booleans()):
        blocks.append(draw(_unclosed_fence))
    sep = draw(st.sampled_from(["\n\n", "\n", "\n\n\n"]))
    return sep.join(blocks)


# ------------------------------------------------------------------ properties


@settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(markdown_text(), st.integers(5, 60), st.integers(0, 20))
def test_chunks_are_exact_slices(raw: str, max_terms: int, overlap: int) -> None:
    chunks = chunk_markdown(raw, max_terms=max_terms, overlap_terms=min(overlap, max_terms - 1))
    for c in chunks:
        assert raw[c.start_offset : c.end_offset] == c.content
        assert c.end_offset > c.start_offset
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    starts = [c.start_offset for c in chunks]
    assert starts == sorted(starts) and len(set(starts)) == len(starts)


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(markdown_text())
def test_every_visible_character_is_in_some_chunk(raw: str) -> None:
    covered = [False] * len(raw)
    for c in chunk_markdown(raw, max_terms=30, overlap_terms=5):
        for i in range(c.start_offset, c.end_offset):
            covered[i] = True
    missing = [i for i, ch in enumerate(raw) if not ch.isspace() and not covered[i]]
    assert not missing


@settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(st.text(max_size=400))
def test_arbitrary_text_never_breaks(raw: str) -> None:
    for c in chunk_markdown(raw, max_terms=20, overlap_terms=5):
        assert raw[c.start_offset : c.end_offset] == c.content


# ------------------------------------------------------------------ examples


def test_empty_and_blank() -> None:
    assert chunk_markdown("") == []
    assert chunk_markdown("\n\n  \n") == []


def test_heading_path() -> None:
    raw = "# A\n\nintro text\n\n## B\n\nbody under b\n\n# C\n\nunder c\n"
    chunks = chunk_markdown(raw)
    by_text = {c.heading_path: c.content for c in chunks}
    assert "body under b" in by_text["A > B"]
    assert "intro text" in by_text["A"]
    assert "under c" in by_text["C"]
    assert all("body under b" not in c.content for c in chunks if c.heading_path != "A > B")


def test_heading_path_strips_closing_hashes_and_resets_deeper_levels() -> None:
    raw = "# A #\n\n### Deep\n\nx\n\n## B ##\n\ny\n"
    paths = [c.heading_path for c in chunk_markdown(raw)]
    assert paths == ["A", "A > Deep", "A > B"]


def test_hash_inside_code_is_not_a_heading() -> None:
    raw = "# Real\n\n```bash\n# not a heading\necho hi\n```\n"
    chunks = chunk_markdown(raw)
    assert [c.heading_path for c in chunks] == ["Real"]


def _paragraph(n_terms: int, word: str = "audit") -> str:
    return " ".join([word] * n_terms) + "."


def test_fenced_code_is_not_split_when_it_fits() -> None:
    code = "```python\n" + "\n".join(f"value_{i} = compute_{i}()" for i in range(12)) + "\n```"
    raw = _paragraph(40) + "\n\n" + code + "\n\n" + _paragraph(40, "log")
    n_code = len(search_terms(code))
    assert n_code < 60
    chunks = chunk_markdown(raw, max_terms=60, overlap_terms=10)
    holding = [c for c in chunks if "value_0" in c.content or "value_11" in c.content]
    assert holding, "code missing"
    assert any(code in c.content for c in holding), "code block was split"
    assert all(len(search_terms(c.content)) <= 60 for c in chunks)


def test_oversized_code_block_is_split() -> None:
    code = "```\n" + "\n".join(f"line_{i} = {i}" for i in range(200)) + "\n```"
    chunks = chunk_markdown(code, max_terms=50, overlap_terms=5)
    assert len(chunks) > 1
    assert all(code[c.start_offset : c.end_offset] == c.content for c in chunks)


def test_chunks_respect_max_terms_and_overlap() -> None:
    raw = " ".join(f"Sentence number {i} talks about audit logs." for i in range(80))
    chunks = chunk_markdown(raw, max_terms=50, overlap_terms=10)
    assert len(chunks) > 3
    for c in chunks:
        assert len(search_terms(c.content)) <= 50
    for prev, nxt in itertools.pairwise(chunks):
        assert nxt.start_offset < prev.end_offset, "consecutive chunks should overlap"
        overlap = raw[nxt.start_offset : prev.end_offset]
        assert 0 < len(search_terms(overlap)) <= 10


def test_single_huge_sentence_splits_on_terms() -> None:
    raw = "監査ログ" * 500  # no punctuation, no whitespace
    chunks = chunk_markdown(raw, max_terms=40, overlap_terms=0)
    assert len(chunks) > 1
    assert "".join(c.content for c in chunks) == raw
    assert all(len(search_terms(c.content)) <= 40 for c in chunks)


def test_japanese_sentences_split_at_maru() -> None:
    raw = "".join(f"第{i}の理由は監査ログの保存期間である。" for i in range(60))
    chunks = chunk_markdown(raw, max_terms=30, overlap_terms=0)
    assert len(chunks) > 1
    for c in chunks[:-1]:
        assert c.content.endswith("。")


def test_offsets_refer_to_unnormalised_text() -> None:
    raw = "# 設計\n\nＰｏｓｔｇｒｅＳＱＬを採用した㍿の設計判断。ｶﾞｰﾄﾞ😀𠮷"
    (chunk,) = chunk_markdown(raw)
    assert raw[chunk.start_offset : chunk.end_offset] == chunk.content
    assert "ＰｏｓｔｇｒｅＳＱＬ" in chunk.content and "㍿" in chunk.content
