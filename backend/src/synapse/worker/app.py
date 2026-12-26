"""Celery application. The worker uses the same package as the API (modular monolith)."""

from contextlib import AbstractContextManager
from typing import Any

from celery import Celery
from celery.schedules import crontab
from celery.signals import (
    setup_logging,
    task_failure,
    task_postrun,
    task_prerun,
    worker_process_init,
    worker_ready,
)
from opentelemetry.trace import SpanKind

from synapse.config import Settings
from synapse.observability.logging import configure_logging, get_logger, where
from synapse.observability.tracing import configure_tracing, span

settings = Settings()
log = get_logger(__name__)

celery_app = Celery("synapse", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # a task killed mid-run is redelivered
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    result_expires=3600,
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"socket_connect_timeout": 2},
    beat_schedule={
        "requeue-stale-import-jobs": {
            "task": "synapse.ingestion.requeue_stale_jobs",
            "schedule": 60.0,
        },
        "requeue-overdue-extractions": {
            "task": "synapse.extraction.requeue_overdue",
            "schedule": crontab(minute=20),
        },
        "daily-maintenance": {
            "task": "synapse.maintenance.daily",
            "schedule": crontab(hour=18, minute=0),  # 03:00 in Japan
        },
    },
)
celery_app.autodiscover_tasks(["synapse.worker"], related_name="tasks")


@setup_logging.connect
def _json_logs(**_: Any) -> None:  # replaces Celery's own setup, which prints exception texts
    configure_logging(settings.log_level)


@task_failure.connect
def _log_failure(
    task_id: str, exception: BaseException, traceback: Any = None, sender: Any = None, **_: Any
) -> None:
    log.error("task_failed", task=sender.name, task_id=task_id,
              error=type(exception).__name__, where=where(exception.__traceback__))  # fmt: skip


@worker_process_init.connect
def _start_tracing(**_: Any) -> None:  # in each child: exporter threads do not survive a fork
    configure_tracing(settings.otlp_endpoint, "synapse-worker")


@worker_ready.connect
def _serve_metrics(**_: Any) -> None:
    if settings.worker_metrics_port:
        from prometheus_client import start_http_server

        from synapse.observability.metrics import registry

        start_http_server(settings.worker_metrics_port, registry=registry())


_open: dict[str, AbstractContextManager[Any]] = {}


@task_prerun.connect
def _before(task_id: str, task: Any, **_: Any) -> None:
    parent = getattr(task.request, "traceparent", None)
    current = span(task.name, kind=SpanKind.CONSUMER,
                   parent={"traceparent": parent} if parent else None, task_id=task_id)  # fmt: skip
    current.__enter__()
    _open[task_id] = current


@task_postrun.connect
def _after(task_id: str, state: str | None = None, **_: Any) -> None:
    current = _open.pop(task_id, None)
    if current is not None:
        current.__exit__(None, None, None)
