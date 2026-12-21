from __future__ import annotations

import asyncio
import json
import logging
import shutil
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import get_settings
from ..core import storage
from ..core.ratelimit import enforce
from ..core.security import InvalidInputError, safe_filename, sanitize_url, upload_extension
from ..db import SessionLocal, get_db
from ..models import Clip, Job, StageRun, new_id, utcnow
from ..pipeline import registry
from ..pipeline.base import STAGE_LABELS, STAGES
from ..pipeline.runner import ensure_stage_runs, get_or_create_run
from ..pipeline.stages import import_stages
from ..schemas import BlobUploadRequest, ClipOut, JobCreate, JobOptions, JobOut, ReprocessRequest, StageOut
from ..workers.tasks import start_job_task

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["jobs"])

UPLOAD_CHUNK = 1024 * 1024


def active_stages() -> list[str]:
    try:
        import_stages()
    except ImportError as exc:
        # API-only install (Vercel API function): the worker image has the media packages.
        log.debug("Pipeline extras are not installed here (%s); listing all stages.", exc)
        return list(STAGES)
    return [s for s in STAGES if s in registry.REGISTRY]


def serialize_job(db: Session, job: Job) -> JobOut:
    runs = ensure_stage_runs(db, job.id)
    stages: list[StageOut] = []
    for stage in active_stages():
        run = runs.get(stage)
        stages.append(StageOut(
            stage=stage,
            label=STAGE_LABELS[stage],
            status=run.status if run else "pending",
            progress=round(run.progress, 4) if run else 0.0,
            message=run.message if run else None,
            error=run.error if run else None,
            attempts=run.attempts if run else 0,
            started_at=run.started_at if run else None,
            finished_at=run.finished_at if run else None,
        ))
    try:
        options = JobOptions.model_validate(job.options or {})
    except ValidationError:
        options = JobOptions()
    clips = [serialize_clip(c) for c in db.scalars(select(Clip).where(Clip.job_id == job.id).order_by(Clip.index))]
    return JobOut(
        id=job.id,
        source_type=job.source_type,
        source_url=job.source_url,
        source_filename=job.source_filename,
        title=job.title,
        duration_sec=job.duration_sec,
        width=job.width,
        height=job.height,
        fps=job.fps,
        rights_confirmed=bool(job.rights_confirmed),
        options=options,
        status=job.status,
        current_stage=job.current_stage,
        progress=round(job.progress, 2),
        error=job.error,
        created_at=job.created_at,
        started_at=job.started_at,
        completed_at=job.completed_at,
        updated_at=job.updated_at,
        stages=stages,
        clips=clips,
    )


def serialize_clip(clip: Clip) -> ClipOut:
    return ClipOut(
        id=clip.id,
        index=clip.index,
        title=clip.title or "",
        description=clip.description or "",
        hashtags=list(clip.hashtags or []),
        hook=clip.hook or "",
        mood=clip.mood or "energetic",
        score=round(float(clip.score or 0.0), 1),
        scores={k: float(v) for k, v in (clip.scores or {}).items()},
        start_sec=clip.start_sec,
        end_sec=clip.end_sec,
        duration_sec=clip.duration_sec,
        status=clip.status,
        error=clip.error,
        width=clip.width,
        height=clip.height,
        music_title=clip.music_title,
    )


def _create_job_with_stages(db: Session, job: Job) -> None:
    db.add(job)
    db.flush()
    # Pre-create pending stage rows so the UI can show the full plan right away.
    for stage in active_stages():
        get_or_create_run(db, job.id, stage).status = "pending"
    db.commit()


QUEUE_ERROR = (
    "The job queue is not reachable. Connect Redis to this project "
    "(REDIS_URL or KV_URL), then try again."
)


class QueueUnavailable(RuntimeError):
    """The Celery broker (Redis) cannot be reached."""


def _enqueue(job_id: str) -> None:
    try:
        start_job_task.apply_async(args=[job_id], retry=True)
    except Exception as exc:  # broker down, bad URL, TLS error, ...
        raise QueueUnavailable(str(exc)) from exc


def _discard_job(db: Session, job_id: str) -> None:
    """Remove a new job that could not be queued, so it does not stay stuck as queued."""
    db.execute(delete(StageRun).where(StageRun.job_id == job_id))
    db.execute(delete(Job).where(Job.id == job_id))
    db.commit()


@router.post("/jobs", response_model=JobOut, status_code=202)
def create_job(
    payload: JobCreate,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    db: Session = Depends(get_db),
) -> JobOut:
    settings = get_settings()
    enforce("jobs", settings.rate_limit_jobs_per_hour, 3600, request)

    if not payload.rights_confirmed:
        raise HTTPException(status_code=422, detail="You must confirm that you have the rights to use this content.")
    try:
        clean_url = sanitize_url(payload.url)
    except InvalidInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    key = (idempotency_key or "").strip()[:128] or None
    if key:
        existing = db.scalar(select(Job).where(Job.idempotency_key == key))
        if existing is not None:
            return serialize_job(db, existing)

    job = Job(
        source_type="url",
        source_url=clean_url,
        rights_confirmed=True,
        options=payload.options.model_dump(),
        idempotency_key=key,
        status="queued",
    )
    try:
        _create_job_with_stages(db, job)
    except IntegrityError:
        db.rollback()
        existing = db.scalar(select(Job).where(Job.idempotency_key == key)) if key else None
        if existing is None:
            raise HTTPException(status_code=409, detail="Could not create the job. Try again.")
        return serialize_job(db, existing)

    try:
        _enqueue(job.id)
    except QueueUnavailable as exc:
        log.error("Could not queue new URL job %s: %s", job.id, exc)
        _discard_job(db, job.id)
        raise HTTPException(status_code=503, detail=QUEUE_ERROR) from exc
    log.info("Created URL job %s for %s", job.id, clean_url)
    db.expire_all()
    job = db.get(Job, job.id)  # type: ignore[assignment]
    return serialize_job(db, job)


def _iter_upload(file: UploadFile) -> Iterator[bytes]:
    while True:
        chunk = file.file.read(UPLOAD_CHUNK)
        if not chunk:
            break
        yield chunk


@router.post("/jobs/upload", response_model=JobOut, status_code=202)
def create_upload_job(
    request: Request,
    file: UploadFile = File(...),
    rights_confirmed: str = Form(...),
    options: str = Form(default=""),
    db: Session = Depends(get_db),
) -> JobOut:
    settings = get_settings()
    enforce("uploads", settings.rate_limit_uploads_per_hour, 3600, request)

    if rights_confirmed.strip().lower() not in ("true", "1", "on", "yes"):
        raise HTTPException(status_code=422, detail="You must confirm that you have the rights to use this content.")
    try:
        ext = upload_extension(file.filename or "")
        if options.strip():
            try:
                parsed_options = JobOptions.model_validate_json(options)
            except ValidationError as exc:
                raise HTTPException(status_code=422, detail=f"Invalid advanced options: {exc.errors()[0].get('msg', 'invalid')}") from exc
        else:
            parsed_options = JobOptions()
    except InvalidInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    job_id = new_id()
    job_dir = settings.jobs_dir / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    dest = job_dir / f"source{ext}"
    limit = settings.max_upload_mb * 1024 * 1024
    size = 0
    try:
        with dest.open("wb") as out:
            for chunk in _iter_upload(file):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail=f"The file is larger than the {settings.max_upload_mb} MB upload limit.")
                out.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        file.file.close()
    if size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="The uploaded file is empty.")

    if storage.remote_enabled(settings):
        # Vercel: the worker runs on another machine, so save the upload to Blob first.
        try:
            storage.put_file(dest, storage.job_rel_key(job_id, dest.name))
        except storage.StorageError as exc:
            dest.unlink(missing_ok=True)
            log.error("Could not save upload for job %s to Blob: %s", job_id, exc)
            raise HTTPException(status_code=502, detail="Could not save the uploaded file to cloud storage. Try again.") from exc

    job = Job(
        id=job_id,
        source_type="upload",
        source_filename=safe_filename(file.filename or f"upload{ext}"),
        rights_confirmed=True,
        options=parsed_options.model_dump(),
        status="queued",
    )
    _create_job_with_stages(db, job)
    try:
        _enqueue(job.id)
    except QueueUnavailable as exc:
        log.error("Could not queue new upload job %s: %s", job.id, exc)
        _discard_job(db, job.id)
        shutil.rmtree(job_dir, ignore_errors=True)
        if storage.remote_enabled(settings):
            try:
                storage.delete_job_artifacts(job_id)
            except storage.StorageError:
                pass
        raise HTTPException(status_code=503, detail=QUEUE_ERROR) from exc
    log.info("Created upload job %s (%s, %.1f MB)", job.id, job.source_filename, size / (1024 * 1024))
    db.expire_all()
    job = db.get(Job, job.id)  # type: ignore[assignment]
    return serialize_job(db, job)


@router.post("/jobs/upload-blob", response_model=JobOut, status_code=202)
def create_upload_job_from_blob(
    payload: BlobUploadRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> JobOut:
    """Create an upload job from a video the browser sent straight to Vercel Blob.

    Vercel Functions reject request bodies over 4.5 MB, so large uploads skip the API
    function and go from the browser to Blob. This endpoint checks the file and queues the job.
    """
    settings = get_settings()
    enforce("uploads", settings.rate_limit_uploads_per_hour, 3600, request)
    if not payload.rights_confirmed:
        raise HTTPException(status_code=422, detail="You must confirm that you have the rights to use this content.")
    try:
        upload_extension(payload.filename)
    except InvalidInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    blob_url = payload.blob_url.strip()
    if not storage.remote_enabled(settings) or not storage.is_public_blob_url(blob_url):
        raise HTTPException(status_code=422, detail="The uploaded file link is not valid.")
    try:
        info = storage.head(blob_url)
    except storage.StorageError as exc:
        log.error("Could not check uploaded blob for a new job: %s", exc)
        raise HTTPException(status_code=502, detail="Could not check the uploaded file. Try again.") from exc
    if info is None:
        raise HTTPException(status_code=422, detail="The uploaded file was not found. Upload it again.")
    size = int(info.get("size") or 0)
    if size <= 0:
        raise HTTPException(status_code=422, detail="The uploaded file is empty.")
    if size > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"The file is larger than the {settings.max_upload_mb} MB upload limit.")

    job = Job(
        source_type="upload",
        source_filename=safe_filename(payload.filename),
        source_blob_url=str(info.get("url") or blob_url),
        rights_confirmed=True,
        options=payload.options.model_dump(),
        status="queued",
    )
    _create_job_with_stages(db, job)
    try:
        _enqueue(job.id)
    except QueueUnavailable as exc:
        log.error("Could not queue new Blob upload job %s: %s", job.id, exc)
        _discard_job(db, job.id)
        raise HTTPException(status_code=503, detail=QUEUE_ERROR) from exc
    log.info("Created upload job %s from Blob (%s, %.1f MB)", job.id, job.source_filename, size / (1024 * 1024))
    db.expire_all()
    job = db.get(Job, job.id)  # type: ignore[assignment]
    return serialize_job(db, job)


def _local_has_source_file(job_dir: Path) -> bool:
    return any(
        p.is_file() and p.name.startswith("source.") and p.suffix.lower() not in (".part", ".json", ".wav", ".tmp")
        for p in job_dir.glob("source.*")
    )


def _has_source_file(job_id: str) -> bool:
    if storage.remote_enabled():
        try:
            return storage.job_has_source(job_id)
        except storage.StorageError as exc:
            log.warning("Could not list Blob files for job %s: %s", job_id, exc)
            return False
    return _local_has_source_file(get_settings().jobs_dir / job_id)


@router.post("/jobs/{job_id}/reprocess", response_model=JobOut, status_code=202)
def reprocess_job(
    job_id: str,
    payload: ReprocessRequest | None = None,
    db: Session = Depends(get_db),
) -> JobOut:
    """Run highlights + render again for an existing job, with new options if given.

    The downloaded file and the transcript are reused when they exist, so this is fast
    and also acts as "retry" for a job that failed after transcription.
    """
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    if job.status in ("queued", "running"):
        raise HTTPException(status_code=409, detail="This job is still running. Wait for it to finish, then try again.")

    job_dir = get_settings().jobs_dir / job_id
    remote = storage.remote_enabled()
    if payload is not None and payload.options is not None:
        job.options = payload.options.model_dump()

    runs = ensure_stage_runs(db, job_id)
    keep_done: set[str] = set()
    ingest_run = runs.get("ingest")
    if ingest_run is not None and ingest_run.status == "done" and _has_source_file(job_id):
        keep_done.add("ingest")
    transcribe_run = runs.get("transcribe")
    transcript_ready = False
    if transcribe_run is not None and transcribe_run.status == "done":
        if remote:
            try:
                transcript_ready = storage.job_file_exists(job_id, "transcript.json")
            except storage.StorageError as exc:
                log.warning("Could not check transcript for job %s: %s", job_id, exc)
        else:
            transcript_ready = (job_dir / "transcript.json").exists()
    if transcript_ready:
        keep_done.add("transcribe")

    now = utcnow()
    for stage in active_stages():
        if stage in keep_done:
            continue
        run = get_or_create_run(db, job_id, stage)
        run.status = "pending"
        run.progress = 0.0
        run.message = None
        run.error = None
        run.attempts = 0
        run.started_at = None
        run.finished_at = None
        run.updated_at = now

    db.execute(delete(Clip).where(Clip.job_id == job_id))
    if remote:
        try:
            storage.delete_job_artifacts(job_id)
        except storage.StorageError as exc:
            log.warning("Could not delete old Blob files for job %s: %s", job_id, exc)
    for name in ("clips", "reframe", "edit", "captions"):
        shutil.rmtree(job_dir / name, ignore_errors=True)
    (job_dir / "clips.zip").unlink(missing_ok=True)
    (job_dir / "clips.json").unlink(missing_ok=True)

    job.status = "queued"
    job.error = None
    job.current_stage = None
    job.progress = 0.0
    job.completed_at = None
    job.updated_at = now
    db.commit()
    try:
        _enqueue(job_id)
    except QueueUnavailable as exc:
        log.error("Could not queue re-processing for job %s: %s", job_id, exc)
        job.status = "failed"
        job.error = QUEUE_ERROR
        job.updated_at = utcnow()
        db.commit()
        raise HTTPException(status_code=503, detail=QUEUE_ERROR) from exc
    log.info("Re-processing job %s (kept: %s)", job_id, ", ".join(sorted(keep_done)) or "nothing")
    db.expire_all()
    return serialize_job(db, db.get(Job, job_id))  # type: ignore[arg-type]


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: str, db: Session = Depends(get_db)) -> JobOut:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return serialize_job(db, job)


@router.get("/jobs/{job_id}/transcript")
def get_transcript(job_id: str, db: Session = Depends(get_db)) -> JSONResponse:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    path = get_settings().jobs_dir / job_id / "transcript.json"
    if not path.exists():
        if storage.remote_enabled():
            try:
                data = storage.job_json(job_id, "transcript.json")
            except storage.StorageError as exc:
                log.warning("Could not load transcript for job %s: %s", job_id, exc)
                raise HTTPException(status_code=502, detail="Could not load the transcript right now.") from exc
            if data is not None:
                return JSONResponse(content=data)
        raise HTTPException(status_code=404, detail="The transcript is not ready yet.")
    return JSONResponse(content=json.loads(path.read_text(encoding="utf-8")))


@router.get("/jobs/{job_id}/source")
def get_source(job_id: str, db: Session = Depends(get_db)) -> FileResponse:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    job_dir = get_settings().jobs_dir / job_id
    for p in sorted(job_dir.glob("source.*")):
        if p.suffix.lower() not in (".part", ".json", ".wav", ".tmp"):
            return FileResponse(p, filename=p.name)
    if storage.remote_enabled():
        try:
            entries = storage.job_prefix_entries(job_id)
        except storage.StorageError as exc:
            log.warning("Could not list source files for job %s: %s", job_id, exc)
            entries = []
        for item in sorted(entries, key=lambda e: e["rel"]):
            rel = item["rel"]
            if "/" in rel or not rel.startswith("source.") or rel.lower().endswith((".part", ".json", ".wav", ".tmp")):
                continue
            try:
                info = storage.head(item["pathname"])
            except storage.StorageError:
                info = None
            if info is not None:
                return RedirectResponse(info["download_url"], status_code=307)
    raise HTTPException(status_code=404, detail="The source video is not ready yet.")


@router.get("/jobs/{job_id}/events")
async def job_events(job_id: str, request: Request) -> StreamingResponse:
    """Server-Sent Events stream of the job state. Safe to reconnect at any time."""
    with SessionLocal() as db:
        if db.get(Job, job_id) is None:
            raise HTTPException(status_code=404, detail="Job not found.")

    async def event_stream() -> AsyncIterator[str]:
        last_key: str | None = None
        last_sent = time.monotonic()
        db = SessionLocal()
        try:
            while True:
                if await request.is_disconnected():
                    break
                db.expire_all()
                job = db.get(Job, job_id)
                if job is None:
                    break
                payload = serialize_job(db, job).model_dump(mode="json")
                key = json.dumps(payload, sort_keys=True, default=str)
                if key != last_key:
                    last_key = key
                    last_sent = time.monotonic()
                    yield f"event: job\ndata: {json.dumps(payload, default=str)}\n\n"
                    if payload["status"] in ("completed", "failed", "cancelled"):
                        break
                elif time.monotonic() - last_sent > 15:
                    last_sent = time.monotonic()
                    yield ": keep-alive\n\n"
                await asyncio.sleep(0.5)
        except asyncio.CancelledError:  # client went away
            raise
        finally:
            db.close()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------------
# Clips and results
# ---------------------------------------------------------------------------


def _get_clip_or_404(db: Session, job_id: str, clip_id: str) -> Clip:
    clip = db.get(Clip, clip_id)
    if clip is None or clip.job_id != job_id:
        raise HTTPException(status_code=404, detail="Clip not found.")
    return clip


def _stream_file(path: Path, request: Request, media_type: str, filename: str | None = None, *, attachment: bool = False):
    """Send a file with HTTP Range support so <video> can seek and stream in the browser."""
    if not path.exists():
        raise HTTPException(status_code=404, detail="The file is not ready yet.")
    size = path.stat().st_size
    disposition = "attachment" if attachment else "inline"
    if filename:
        headers_extra = {"Content-Disposition": f'{disposition}; filename="{filename}"'}
    else:
        headers_extra = {"Content-Disposition": disposition}
    range_header = request.headers.get("range") or request.headers.get("Range")
    start, end = 0, size - 1
    status_code = 200
    if range_header and range_header.startswith("bytes="):
        spec = range_header[len("bytes="):].split(",")[0].strip()
        try:
            a, _, b = spec.partition("-")
            if a == "":  # suffix range: last N bytes
                length = int(b)
                start = max(0, size - length)
            else:
                start = int(a)
                if b:
                    end = min(size - 1, int(b))
            if start > end or start >= size:
                raise ValueError
            status_code = 206
        except ValueError:
            return JSONResponse(status_code=416, content={"detail": "Invalid range."}, headers={"Content-Range": f"bytes */{size}"})
    length = end - start + 1
    base_headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Cache-Control": "private, max-age=60",
        **headers_extra,
    }
    if status_code == 206:
        base_headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    def iter_range() -> Iterator[bytes]:
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(256 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(iter_range(), status_code=status_code, media_type=media_type, headers=base_headers)


@router.get("/jobs/{job_id}/clips", response_model=list[ClipOut])
def list_clips(job_id: str, db: Session = Depends(get_db)) -> list[ClipOut]:
    if db.get(Job, job_id) is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    return [serialize_clip(c) for c in db.scalars(select(Clip).where(Clip.job_id == job_id).order_by(Clip.index))]


@router.get("/jobs/{job_id}/clips/{clip_id}/video")
def clip_video(job_id: str, clip_id: str, request: Request, download: int = 0, db: Session = Depends(get_db)):
    clip = _get_clip_or_404(db, job_id, clip_id)
    if clip.status != "rendered" or not clip.video_path:
        raise HTTPException(status_code=404, detail="This clip is not rendered yet.")
    if storage.remote_enabled():
        try:
            info = storage.head(storage.job_rel_key(job_id, clip.video_path))
        except storage.StorageError as exc:
            log.warning("Could not look up clip %s in Blob: %s", clip.id, exc)
            info = None
        if info is None:
            raise HTTPException(status_code=404, detail="This clip is not rendered yet.")
        return RedirectResponse(info["download_url"] if download else info["url"], status_code=307)
    path = get_settings().jobs_dir / job_id / clip.video_path
    return _stream_file(path, request, "video/mp4", filename=f"clip-{clip.index + 1:02d}.mp4", attachment=bool(download))


@router.get("/jobs/{job_id}/clips/{clip_id}/thumbnail")
def clip_thumbnail(job_id: str, clip_id: str, db: Session = Depends(get_db)):
    clip = _get_clip_or_404(db, job_id, clip_id)
    if not clip.thumb_path:
        raise HTTPException(status_code=404, detail="This clip has no thumbnail yet.")
    path = get_settings().jobs_dir / job_id / clip.thumb_path
    if path.exists():
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=300"})
    if storage.remote_enabled():
        try:
            info = storage.head(storage.job_rel_key(job_id, clip.thumb_path))
        except storage.StorageError:
            info = None
        if info is not None:
            return RedirectResponse(info["url"], status_code=307)
    raise HTTPException(status_code=404, detail="This clip has no thumbnail yet.")


@router.get("/jobs/{job_id}/zip")
def job_zip(job_id: str, request: Request, db: Session = Depends(get_db)) -> StreamingResponse:
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found.")
    path = get_settings().jobs_dir / job_id / "clips.zip"
    if path.exists():
        return _stream_file(path, request, "application/zip", filename="clipforge-clips.zip", attachment=True)
    if storage.remote_enabled():
        try:
            info = storage.head(storage.job_rel_key(job_id, "clips.zip"))
        except storage.StorageError:
            info = None
        if info is not None:
            return RedirectResponse(info["download_url"], status_code=307)
    raise HTTPException(status_code=404, detail="The clips are not ready yet.")
