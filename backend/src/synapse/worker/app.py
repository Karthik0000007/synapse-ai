"""Celery application. The worker uses the same package as the API (modular monolith)."""

from celery import Celery

from synapse.config import Settings

settings = Settings()

celery_app = Celery("synapse", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_acks_late=True,  # a task killed mid-run is redelivered
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    broker_connection_retry_on_startup=True,
)
celery_app.autodiscover_tasks(["synapse.worker"], related_name="tasks")
