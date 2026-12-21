from __future__ import annotations

from celery import Celery

from ..config import get_settings

_settings = get_settings()


def broker_url(url: str) -> str:
    """Celery needs an explicit TLS setting for rediss:// brokers (e.g. Upstash on Vercel)."""
    if url.startswith("rediss://") and "ssl_cert_reqs" not in url:
        url += ("&" if "?" in url else "?") + "ssl_cert_reqs=CERT_REQUIRED"
    return url


celery_app = Celery(
    "clipforge",
    broker=broker_url(_settings.resolved_redis_url),
    include=["app.workers.tasks"],
)

celery_app.conf.update(
    task_default_queue="clipforge",
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_ignore_result=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    worker_max_tasks_per_child=20,
    task_always_eager=_settings.celery_eager,
    task_eager_propagates=False,
    timezone="UTC",
    broker_connection_retry_on_startup=True,
    beat_schedule={
        "requeue-stale-jobs": {
            "task": "clipforge.requeue_stale_jobs",
            "schedule": 60.0,
        },
    },
)
