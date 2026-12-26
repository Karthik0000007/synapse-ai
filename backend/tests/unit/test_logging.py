"""Structured logging: fields are data, and reserved LogRecord names never crash a call."""

import json
import logging
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

from synapse.observability.logging import JsonFormatter, get_logger


def test_reserved_field_names_do_not_crash(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="synapse.test")
    log = get_logger("synapse.test")
    log.info("job_finished", created=3, name="x", msg="y", levelname="z")
    (record,) = caplog.records
    payload = json.loads(JsonFormatter().format(record))
    assert payload["event"] == "job_finished"
    assert payload["created_"] == 3
    assert payload["name_"] == "x"
    assert payload["level"] == "info"


SERVER = """
import logging, sys
import uvicorn
from synapse.api.main import create_app

def app():
    api = create_app()

    @api.get("/broken")
    async def broken() -> None:
        raise ValueError("SECRET-TEXT in a document")

    @api.get("/library")
    async def library() -> None:
        try:
            raise ValueError("SECRET-TEXT from a library")
        except ValueError:
            logging.getLogger("uvicorn.error").exception("Failed: %s", "SECRET-TEXT")
            logging.getLogger("asyncio").error("Never retrieved\\nfuture: SECRET-TEXT")

    return api

uvicorn.run(app, factory=True, port=int(sys.argv[1]), access_log=False)
"""


def test_the_running_server_never_logs_the_text_of_an_exception() -> None:
    """Through the real server: uvicorn installs log handlers of its own."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "SYNAPSE_EMBEDDING_MODEL": "", "PYTHONIOENCODING": "utf-8"}
    server = subprocess.Popen([sys.executable, "-c", SERVER, str(port)], env=env,  # noqa: S603
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(300):
            try:
                httpx.get(f"{base}/healthz", timeout=30)
                break
            except httpx.TransportError:
                time.sleep(0.2)
        reply = httpx.get(f"{base}/broken", timeout=30)
        httpx.get(f"{base}/library", timeout=30)
    finally:
        server.terminate()
        output = server.communicate(timeout=10)[0].decode()

    assert reply.status_code == 500
    assert reply.json() == {"error": {"code": "internal_error"}}
    assert reply.headers["cache-control"] == "no-store"
    assert "SECRET-TEXT" not in output
    events = [json.loads(line) for line in output.splitlines() if line.startswith("{")]
    failed = next(e for e in events if e["event"] == "request_failed")
    assert (failed["error"], failed["route"], failed["method"]) == ("ValueError", "/broken", "GET")
    assert ":" in failed["where"]
    assert {"Failed: %s", "Never retrieved"} <= {e["event"] for e in events}
    assert "uvicorn.access" not in {e["logger"] for e in events}  # it would hold search texts


def test_the_worker_logs_json_without_the_text_of_an_exception(
    capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    from celery.app.log import Logging

    from synapse.observability import logging as ours
    from synapse.worker.app import celery_app

    @celery_app.task(name="tests.broken")
    def broken() -> None:
        raise ValueError("SECRET-TEXT in a document")

    root = logging.getLogger()
    before, level = root.handlers[:], root.level
    monkeypatch.setattr(ours, "_configured", False)
    monkeypatch.setattr(Logging, "already_setup", False)
    try:
        celery_app.log.setup_logging_subsystem()
        ours.get_logger("synapse.test").info("job_started", job_id="j-1")
        # The same path as in the worker, with its error logging.
        from celery.app.trace import build_tracer

        build_tracer(broken.name, broken, app=celery_app, eager=False, propagate=False)(
            "task-1", (), {}, {"id": "task-1", "ignore_result": True, "is_eager": False}
        )
    finally:
        root.handlers[:] = before
        root.setLevel(level)
        del celery_app.tasks["tests.broken"]

    output = "".join(capfd.readouterr())
    assert "SECRET-TEXT" not in output
    events = [json.loads(line) for line in output.splitlines()]
    assert next(e for e in events if e["event"] == "job_started")["job_id"] == "j-1"
    failed = next(e for e in events if e["event"] == "task_failed")
    assert (failed["error"], failed["task"]) == ("ValueError", "tests.broken")
