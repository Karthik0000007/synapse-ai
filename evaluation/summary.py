"""Writes the result tables of the documents from the reports, between two markers.

    make results            (a unit test fails if a document is out of date)

Nobody types a measured number by hand, so a document cannot disagree with its report.
"""

import json
import re
from pathlib import Path
from typing import Any, Literal

from evaluation.metrics import bootstrap_mean

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "evaluation" / "reports"
DOCUMENTS = ("README.md", "README.ja.md", "docs/evaluation-report.md", "docs/performance-report.md")

Language = Literal["en", "ja"]
Report = dict[str, Any]
Key = tuple[str, str]

STAGES = {
    "en": {"R0": "PostgreSQL full-text search", "R1": "BM25 over Japanese word analysis",
           "R2": "Vectors only", "R3": "BM25 + vectors", "R4": "+ decision graph",
           "R5": "+ reranking"},
    "ja": {"R0": "PostgreSQL標準の全文検索", "R1": "形態素解析 + BM25", "R2": "ベクトル検索のみ",
           "R3": "BM25 + ベクトル検索", "R4": "+ 意思決定のグラフ", "R5": "+ リランキング"},
}  # fmt: skip
HEADINGS = {
    "en": ("Search", "Model", "All", "Japanese", "English", "Other language", "p50 / p95"),
    "ja": ("検索方法", "モデル", "全体", "日本語", "英語", "言語をまたぐ質問", "p50 / p95"),
}


def interval(value: dict[str, Any]) -> str:
    low, high = value["ci95"]
    return f"{value['mean']:.2f} ({low:.2f}–{high:.2f})"


def _table(head: tuple[str, ...], rows: list[list[str]]) -> str:
    lines = [list(head), ["---"] * len(head), *rows]
    return "\n".join("| " + " | ".join(line) + " |" for line in lines)


def newest(folder: Path) -> dict[Key, Report]:
    """The latest search report on the development questions for each stage and model."""
    found: dict[Key, Report] = {}
    for path in folder.glob("*-R[0-5]*-dev.json"):
        report = json.loads(path.read_text(encoding="utf-8"))
        model = (report["embedding"] or {}).get("model", "").split("/")[-1]
        key = (report["stage"], model)
        if key not in found or found[key]["at"] < report["at"]:
            found[key] = report
    return dict(sorted(found.items(), key=lambda item: (item[0][1], item[0][0])))


def search_table(
    reports: dict[Key, Report], language: Language, measure: str = "recall_at_5"
) -> str:
    rows = []
    for (stage, model), report in reports.items():
        parts = [report["results"][p][measure] for p in
                 ("all", "language:ja", "language:en", "category:cross_language")]  # fmt: skip
        ms = report["results"]["latency_ms"]
        rows.append([f"{stage} {STAGES[language][stage]}", model or "–", *map(interval, parts),
                     f"{ms['p50']:.0f} / {ms['p95']:.0f} ms"])  # fmt: skip
    return _table(HEADINGS[language], rows)


# Which stage is compared with which. The last word of a model's name is enough here.
_E5, _RURI = "multilingual-e5-small", "ruri-v3-130m"
PAIRS: tuple[tuple[Key, Key], ...] = (
    (("R0", ""), ("R1", "")),
    (("R1", ""), ("R2", _E5)),
    (("R1", ""), ("R2", _RURI)),
    (("R2", _E5), ("R2", _RURI)),
    (("R1", ""), ("R3", _RURI)),
    (("R3", _E5), ("R3", _RURI)),
    (("R2", _RURI), ("R3", _RURI)),
    (("R4", _E5), ("R5", _E5)),
    (("R4", _RURI), ("R5", _RURI)),
)


def paired_row(before: Report, after: Report, measure: str = "recall5") -> list[str]:
    """The mean difference, the questions that got better and worse, and whether the 95%
    interval of the difference excludes zero."""
    a, b = ({r["id"]: r[measure] for r in x["rows"] if r[measure] is not None}
            for x in (before, after))  # fmt: skip
    if a.keys() != b.keys():
        raise ValueError("the reports are about different questions")
    gains = [b[i] - a[i] for i in a]
    low, high = bootstrap_mean(gains)
    return [
        f"{sum(gains) / len(gains):+.2f} ({low:+.2f} to {high:+.2f})",
        str(sum(g > 0 for g in gains)),
        str(sum(g < 0 for g in gains)),
        "yes" if low > 0 or high < 0 else "no",
    ]


def paired_table(reports: dict[Key, Report]) -> str:
    rows = [
        [" ".join(old).strip(), " ".join(new).strip(), *paired_row(reports[old], reports[new])]
        for old, new in PAIRS
        if old in reports and new in reports
    ]
    return _table(("From", "To", "Recall@5", "Better", "Worse", "Clear difference?"), rows)


def load_table(folder: Path) -> str:
    rows = []
    for path in sorted(folder.glob("*-load-*.json")):
        report = json.loads(path.read_text(encoding="utf-8"))
        for r in report["results"]:
            rows.append([report["stage"], (report["model"] or "–").split("/")[-1],
                         f"{r['documents']:,}", f"{r['chunks']:,}", str(r["people"]),
                         f"{r['p50_ms']:.0f} ms", f"{r['p95_ms']:.0f} ms",
                         str(r["per_second"])])  # fmt: skip
    return _table(
        ("Stage", "Model", "Documents", "Passages", "At once", "p50", "p95", "Per second"), rows
    )


def fill(document: str, blocks: dict[str, str]) -> str:
    for name in re.findall(r"<!-- begin:([\w-]+) -->", document):
        content = blocks[name]
        pattern = re.compile(rf"(<!-- begin:{name} -->\n).*?(\n?<!-- end:{name} -->)", re.DOTALL)
        if not pattern.search(document):
            raise ValueError(f"marker {name} is not closed")
        document = pattern.sub(
            lambda _, n=name, c=content: f"<!-- begin:{n} -->\n{c}\n<!-- end:{n} -->", document
        )
    return document


def outdated() -> dict[str, str]:
    """Documents whose tables differ from the newest reports, with their new content."""
    reports = newest(REPORTS)
    blocks = {
        "search-en": search_table(reports, "en"),
        "search-ja": search_table(reports, "ja"),
        "evidence-en": search_table(reports, "en", "evidence_recall"),
        "paired": paired_table(reports),
        "load": load_table(REPORTS),
    }
    changed = {}
    for name in DOCUMENTS:
        before = (ROOT / name).read_text(encoding="utf-8")
        after = fill(before, blocks)
        if before != after:
            changed[name] = after
    return changed


def main() -> None:
    changed = outdated()
    for name, content in changed.items():
        (ROOT / name).write_text(content, encoding="utf-8", newline="\n")
    print("updated:", ", ".join(changed) or "nothing")


if __name__ == "__main__":
    main()
