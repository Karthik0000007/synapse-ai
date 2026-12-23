"""Structured logging: fields are data, and reserved LogRecord names never crash a call."""

import json
import logging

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
