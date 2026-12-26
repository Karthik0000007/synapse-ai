"""An on-disk cache of model replies, so that re-running extraction is not paid for twice.

The files contain model output, so the cache is git-ignored and refuses any organisation
that does not allow training providers. In practice that means public and synthetic data only.
"""

import asyncio
import contextlib
import hashlib
import json
import os
import secrets
import time
from pathlib import Path

from pydantic import BaseModel

from synapse.llm.base import DataPolicyError, LLMClient, LLMResult, Usage, extractor_version


class CachedClient:
    def __init__(self, inner: LLMClient, directory: Path, *, allow_training: bool) -> None:
        if not allow_training:
            raise DataPolicyError
        self.model = inner.model
        self.context_window = inner.context_window
        self._inner = inner
        self._directory = directory

    async def structured[T: BaseModel](
        self, *, system: str, data: str, schema: type[T], max_tokens: int
    ) -> LLMResult[T]:
        version = extractor_version(self.model, system, schema)
        key = hashlib.sha256(json.dumps([version, max_tokens, data]).encode()).hexdigest()
        path = self._directory / key[:2] / f"{key}.json"

        hit = await asyncio.to_thread(_load, path, schema)
        if hit is not None:
            return LLMResult(hit, Usage(0, 0), 0, version, cached=True)
        result = await self._inner.structured(
            system=system, data=data, schema=schema, max_tokens=max_tokens
        )
        await asyncio.to_thread(_store, path, result.value.model_dump_json())
        return result


def _load[T: BaseModel](path: Path, schema: type[T]) -> T | None:
    try:
        return schema.model_validate_json(path.read_bytes())
    except (OSError, ValueError):  # missing, unreadable or corrupt: all are misses
        return None


def _store(path: Path, content: str) -> None:
    """Write to a temporary name first, so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(f".{secrets.token_hex(4)}.tmp")
    temporary.write_text(content, encoding="utf-8")
    os.replace(temporary, path)


def purge_cache(directory: Path, *, older_than_days: int = 0) -> int:
    """Delete the replies, which can quote documents. File names say nothing about whose
    document it was, so deleting any document clears the whole cache: it only saves money."""
    limit = time.time() - older_than_days * 86_400
    removed = 0
    for path in directory.glob("??/*"):
        with contextlib.suppress(FileNotFoundError):  # another process was faster
            if path.suffix in (".json", ".tmp") and path.stat().st_mtime <= limit:
                path.unlink()
                removed += 1
    return removed
