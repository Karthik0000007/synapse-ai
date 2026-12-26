"""Writes the API reference: `python -m synapse.api.openapi ../docs/openapi.json`.

The web app's types are generated from this file, so CI fails when it is out of date.
"""

import json
import sys
from pathlib import Path

from synapse.api.main import create_app


def render() -> str:
    return json.dumps(create_app().openapi(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(render(), encoding="utf-8", newline="\n")
