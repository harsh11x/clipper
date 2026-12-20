from __future__ import annotations

import logging

from ..config import get_settings
from ..pipeline import registry, runner  # noqa: F401  (registry fills on import)
from ..pipeline.base import ClipForgeError
from ..pipeline.stages import import_stages
from .celery_app import celery_app

log = logging.getLogger(__name__)


@celery_app.task(bind=True, name="clipforge.run_stage", max_retries=None)
def run_stage_task(self, job_id: str, stage: str) -> None:
    import_stages()
    settings = get_settings()
    max_retries = settings.max_stage_retries
    try_no = self.request.retries + 1
    try:
        runner.run_stage(job_id, stage, try_number=try_no)
    except ClipForgeError as exc:
        retries_done = self.request.retries
        if exc.retryable and retries_done < max_retries:
            backoff = min(120, 5 * (2 ** retries_done))
            runner.mark_retrying(job_id, stage, exc.message, retry_in=backoff)
            log.warning("Stage %s for job %s failed (try %s): %s. Retrying in %ss", stage, job_id, try_no, exc.message, backoff)
            raise self.retry(exc=exc, countdown=backoff, max_retries=max_retries)
        runner.mark_failed(job_id, stage, exc.message)
        log.error("Stage %s for job %s failed permanently: %s", stage, job_id, exc.message)
    except Exception as exc:  # safety net: always end in a failed state with a message
        log.exception("Unhandled error in stage %s for job %s", stage, job_id)
        runner.mark_failed(job_id, stage, f"Unexpected error: {exc}")


@celery_app.task(name="clipforge.requeue_stale_jobs")
def requeue_stale_jobs_task() -> int:
    import_stages()
    return runner.requeue_stale_jobs()


@celery_app.task(name="clipforge.start_job")
def start_job_task(job_id: str) -> None:
    import_stages()
    runner.start_job(job_id)
