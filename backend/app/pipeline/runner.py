"""Pipeline orchestration: stage execution, checkpoints, next-stage dispatch."""

from __future__ import annotations

import logging
import shutil
import traceback
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..core import storage
from ..db import SessionLocal, init_db
from ..models import Job, StageRun, utcnow
from . import registry
from .base import STAGE_WEIGHTS, STAGES, ClipForgeError, PermanentError, StageContext, TransientError

log = logging.getLogger(__name__)

_db_ready = False


def _ensure_db() -> None:
    """Create tables once per process (the worker daemon can start before the API)."""
    global _db_ready
    if _db_ready:
        return
    init_db()
    _db_ready = True


def ensure_stage_runs(db: Session, job_id: str) -> dict[str, StageRun]:
    runs = {r.stage: r for r in db.scalars(select(StageRun).where(StageRun.job_id == job_id))}
    return runs


def get_or_create_run(db: Session, job_id: str, stage: str) -> StageRun:
    run = db.scalar(select(StageRun).where(StageRun.job_id == job_id, StageRun.stage == stage))
    if run is None:
        run = StageRun(job_id=job_id, stage=stage, status="pending")
        db.add(run)
        db.flush()
    return run


def compute_overall_progress(db: Session, job: Job) -> float:
    """Overall 0..100 progress over the stages that are active in this build."""
    active = [s for s in STAGES if s in registry.REGISTRY]
    runs = ensure_stage_runs(db, job.id)
    total = sum(STAGE_WEIGHTS[s] for s in active) or 1.0
    done = 0.0
    for s in active:
        run = runs.get(s)
        if run is None:
            continue
        if run.status == "done":
            done += STAGE_WEIGHTS[s]
        elif run.status == "running":
            done += STAGE_WEIGHTS[s] * max(0.0, min(1.0, run.progress))
    return round(min(100.0, 100.0 * done / total), 2)


def _dispatch(job_id: str, stage: str) -> None:
    from ..workers.tasks import run_stage_task

    if get_settings().celery_eager:
        run_stage_task.apply(args=[job_id, stage])
    else:
        run_stage_task.apply_async(args=[job_id, stage], retry=True)


def _next_stage_after(db: Session, job_id: str, after: str | None) -> str | None:
    runs = ensure_stage_runs(db, job_id)
    start = 0 if after is None else STAGES.index(after) + 1
    for stage in STAGES[start:]:
        if stage not in registry.REGISTRY:
            continue
        run = runs.get(stage)
        if run is None or run.status != "done":
            return stage
    return None


def start_job(job_id: str) -> None:
    """Queue the first unfinished stage of a job (or mark it complete)."""
    _ensure_db()
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None or job.status in ("completed", "failed", "cancelled"):
            return
        nxt = _next_stage_after(db, job_id, None)
        if nxt is None:
            _finish_job(db, job)
            return
        job.status = "queued"
        job.error = None
        job.updated_at = utcnow()
        db.commit()
    _dispatch(job_id, nxt)


def _finish_job(db: Session, job: Job) -> None:
    job.status = "completed"
    job.current_stage = None
    job.progress = 100.0
    job.error = None
    now = utcnow()
    job.completed_at = now
    job.updated_at = now
    db.commit()


def _advance(job_id: str, completed_stage: str) -> None:
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None or job.status == "cancelled":
            return
        nxt = _next_stage_after(db, job_id, completed_stage)
        if nxt is None:
            _finish_job(db, job)
            return
        job.status = "queued"
        job.updated_at = utcnow()
        db.commit()
    _dispatch(job_id, nxt)


def run_stage(job_id: str, stage: str, try_number: int = 1) -> None:
    """Run one stage. Idempotent: a finished stage is skipped and the pipeline moves on."""
    _ensure_db()
    fn = registry.REGISTRY.get(stage)
    if fn is None:
        raise PermanentError(f"Stage '{stage}' is not available in this build.")

    settings = get_settings()
    remote = storage.remote_enabled(settings)
    db = SessionLocal()
    ctx: StageContext | None = None
    try:
        job = db.get(Job, job_id)
        if job is None:
            log.warning("Job %s not found; skipping stage %s", job_id, stage)
            return
        if job.status == "cancelled":
            return
        run = get_or_create_run(db, job_id, stage)
        if run.status == "done":
            db.commit()
            _advance(job_id, stage)
            return

        now = utcnow()
        job.status = "running"
        job.current_stage = stage
        job.error = None
        job.started_at = job.started_at or now
        job.updated_at = now
        run.status = "running"
        run.attempts = try_number
        run.error = None
        run.started_at = now
        run.finished_at = None
        run.updated_at = now
        db.commit()

        job_dir = settings.jobs_dir / job_id
        job_dir.mkdir(parents=True, exist_ok=True)
        if remote:
            # Vercel: pull the files saved by earlier stages (or the API upload) into this machine's disk.
            try:
                storage.pull_job(job_id, job_dir)
            except Exception as exc:
                raise TransientError(f"Could not load the job files from cloud storage: {exc}") from exc
        ctx = StageContext(job_id=job_id, settings=settings, db=db, job=job, stage=stage, run=run, job_dir=job_dir)

        try:
            output = fn(ctx) or {}
        except ClipForgeError:
            raise
        except Exception as exc:  # unexpected bug or library error
            log.error("Stage %s for job %s crashed:\n%s", stage, job_id, traceback.format_exc())
            raise PermanentError(f"Unexpected error in {stage}: {exc}") from exc

        if remote:
            # Vercel: save this stage's files before the next stage (maybe on another machine) starts.
            try:
                storage.push_job(job_id, job_dir)
            except Exception as exc:
                log.error("Stage %s for job %s: cloud storage upload failed: %s", stage, job_id, exc)
                raise TransientError(f"Could not save the results to cloud storage: {exc}") from exc

        run = get_or_create_run(db, job_id, stage)
        job = db.get(Job, job_id)  # type: ignore[assignment]
        run.status = "done"
        run.progress = 1.0
        run.output = output
        run.error = None
        run.finished_at = utcnow()
        run.updated_at = utcnow()
        if output.get("summary"):
            run.message = str(output["summary"])
        job.progress = compute_overall_progress(db, job)
        job.updated_at = utcnow()
        db.commit()
    finally:
        if ctx is not None:
            shutil.rmtree(ctx.work_dir, ignore_errors=True)
        db.close()

    _advance(job_id, stage)


def mark_retrying(job_id: str, stage: str, message: str, retry_in: int) -> None:
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None or job.status == "cancelled":
            return
        run = get_or_create_run(db, job_id, stage)
        run.status = "pending"
        run.error = message
        run.message = f"{message} Retrying in {retry_in}s."
        run.updated_at = utcnow()
        job.status = "queued"
        job.error = None
        job.updated_at = utcnow()
        db.commit()


def mark_failed(job_id: str, stage: str, message: str) -> None:
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            return
        run = get_or_create_run(db, job_id, stage)
        now = utcnow()
        run.status = "failed"
        run.error = message
        run.message = message
        run.finished_at = now
        run.updated_at = now
        job.status = "failed"
        job.error = message
        job.updated_at = now
        db.commit()


def requeue_stale_jobs() -> int:
    """Re-dispatch jobs that were left running by a crashed worker. Returns the count."""
    settings = get_settings()
    cutoff = utcnow() - timedelta(seconds=settings.stale_job_seconds)
    requeued = 0
    with SessionLocal() as db:
        stale = db.scalars(
            select(Job).where(Job.status.in_(["running", "queued"]), Job.updated_at < cutoff)
        ).all()
        for job in stale:
            stage = job.current_stage or _next_stage_after(db, job.id, None)
            if stage is None:
                continue
            log.warning("Re-queueing stale job %s at stage %s", job.id, stage)
            run = get_or_create_run(db, job.id, stage)
            if run.status == "running":
                run.status = "pending"
                run.updated_at = utcnow()
            job.status = "queued"
            job.updated_at = utcnow()
            requeued += 1
            db.commit()
            _dispatch(job.id, stage)
    return requeued
