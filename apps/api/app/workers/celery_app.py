from celery import Celery
from kombu import Queue

from app.config import settings

redis_url = settings().redis_url.get_secret_value()
celery = Celery(
    "specforge",
    broker=redis_url,
    backend=redis_url,
    include=["app.workers.ingest_tasks", "app.workers.sandbox_tasks"],
)
celery.conf.update(
    task_queues=(Queue("doc_ingest"), Queue("sandbox_exec")),
    task_default_queue="doc_ingest",
    task_create_missing_queues=False,
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    result_expires=3600,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 1800},
)


@celery.task(name="specforge.probe")
def probe() -> str:
    return "ok"
