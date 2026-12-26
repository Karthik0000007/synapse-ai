"""Structured JSON logging.

Rule: log IDs, counts, durations and error codes only. Never source text,
prompts, answers, emails or tokens. Callers pass keyword fields; there is no free-text payload.

Libraries do not know this rule. Uvicorn and Celery print the text of an exception, and that text
can quote a document. So `configure_logging` takes over their loggers, and a record from outside
Synapse keeps only its message template, without the values.
"""

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any

_RESERVED = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime"}


def where(traceback: TracebackType | None) -> str | None:
    """`file:line` of the last Synapse function in a traceback, else of the last function."""
    found = None
    ours = False
    while traceback is not None:
        path = Path(traceback.tb_frame.f_code.co_filename)
        mine = "synapse" in path.parts and "site-packages" not in path.parts
        if mine or not ours:
            found = f"{path.name}:{traceback.tb_lineno}"
        ours = ours or mine
        traceback = traceback.tb_next
    return found


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ours = record.name.split(".")[0] == "synapse"
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname.lower(),
            "logger": record.name,
            "event": record.getMessage() if ours else str(record.msg).split("\n")[0][:200],
        }
        if ours:
            payload.update({k: v for k, v in vars(record).items() if k not in _RESERVED})
        if record.exc_info and record.exc_info[0] is not None:
            payload["error"] = record.exc_info[0].__name__  # type only, never the message
            payload["where"] = where(record.exc_info[2])
        return json.dumps(payload, default=str, ensure_ascii=False)


_configured = False


def configure_logging(level: str = "INFO") -> None:
    global _configured
    if _configured:
        return
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error", "celery", "celery.task"):
        library = logging.getLogger(name)
        library.handlers[:] = []
        library.propagate = True
    access = logging.getLogger("uvicorn.access")  # one line per request, with the search text
    access.handlers[:] = []
    access.propagate = False
    # httpx logs full request URLs at INFO; keep it at WARNING.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    _configured = True


class EventLogger:
    """`log.info("event_name", job_id=..., count=...)`, with fields as structured data."""

    def __init__(self, name: str) -> None:
        self._log = logging.getLogger(name)

    def _emit(self, level: int, event: str, **fields: Any) -> None:
        if self._log.isEnabledFor(level):
            # `created`, `name`, `msg` ... are LogRecord attributes; logging raises KeyError
            # if `extra` uses them, so such fields get a trailing underscore.
            safe = {f"{k}_" if k in _RESERVED else k: v for k, v in fields.items()}
            self._log.log(level, event, extra=safe, stacklevel=3)

    def debug(self, event: str, **fields: Any) -> None:
        self._emit(logging.DEBUG, event, **fields)

    def info(self, event: str, **fields: Any) -> None:
        self._emit(logging.INFO, event, **fields)

    def warning(self, event: str, **fields: Any) -> None:
        self._emit(logging.WARNING, event, **fields)

    def error(self, event: str, **fields: Any) -> None:
        self._emit(logging.ERROR, event, **fields)


def get_logger(name: str) -> EventLogger:
    return EventLogger(name)
