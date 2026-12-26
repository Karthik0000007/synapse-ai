"""A stand-in model for demos and browser tests without an LLM (`SYNAPSE_LLM_PROVIDER=fake`).

It recognises the synthetic company's documents and returns the facts planted in them, read
from FACTS.yaml. For any other text it returns no decisions. Asked a question, it repeats the
first decision in the evidence word for word. It says nothing about the quality of a real model.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from synapse.llm.fake import Script


@lru_cache(maxsize=1)
def _decisions(path: Path) -> list[dict[str, Any]]:
    facts = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [d["decision"] for d in facts["documents"] if "decision" in d]


def _answer(decision: dict[str, Any], data: str) -> dict[str, Any]:
    lines = data.splitlines()
    reference = decision.get("supersedes")
    said = next((ln for ln in lines if reference and reference in ln and "ADR" in ln
                 and not ln.startswith("#")), "")  # fmt: skip
    return {
        "title": decision["title"],
        "chosen_option": decision["chosen_option"],
        "status": decision["status"],
        "confidence": 0.9,
        "quotes": [decision["quote"]],
        "date_quote": next((ln for ln in lines if decision["decision_date"] in ln), ""),
        "statements": [
            {"kind": s["kind"], "body": " ".join(s["quote"].split()), "provenance": "explicit",
             "quotes": [s["quote"]]}
            for s in decision["statements"]
        ],
        "entities": decision["entities"],
        "replaces": [{"reference": reference, "quote": said}] if said else [],
        "replaced_by": [],
    }  # fmt: skip


def _reply(data: str) -> dict[str, Any]:
    items = [e for e in json.loads(data)["evidence"] if "decision" in e]
    claims = [
        {"text": e["text"], "evidence_ids": [e["id"]],
         "kind": "inferred" if e["provenance"] == "inferred" else "documented"}
        for e in items
        if e["decision"] == items[0]["decision"]
    ]  # fmt: skip
    missing = "" if claims else "承認済みの決定が見つかりませんでした。"
    return {"sufficient": bool(claims), "claims": claims, "missing": missing}


def facts_script(path: Path) -> Script:
    def script(_system: str, data: str, schema: type[BaseModel]) -> dict[str, Any]:
        if "claims" in schema.model_fields:  # a question, not a document
            return _reply(data)
        found = [_answer(d, data) for d in _decisions(path) if d["quote"] in data]
        return {"decisions": found}

    return script
