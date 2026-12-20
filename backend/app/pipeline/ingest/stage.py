"""Ingest stage: download (or accept an upload) and record source metadata."""

from __future__ import annotations

import logging

from ...models import utcnow
from ..base import PermanentError, StageContext
from ..registry import register_stage
from . import upload, ytdlp  # noqa: F401  (register providers)
from .provider import get_provider

log = logging.getLogger(__name__)


@register_stage("ingest")
def ingest_stage(ctx: StageContext) -> dict:
    ctx.progress(0.01, "Starting download…", force=True)
    try:
        provider = get_provider(ctx.job.source_type)
    except KeyError as exc:
        raise PermanentError(f"Unsupported source type: {ctx.job.source_type}") from exc
    try:
        result = provider.fetch(ctx, ctx.job_dir, lambda p, msg: ctx.progress(p, msg))
    except Exception:
        raise

    job = ctx.job
    job.title = result.title or job.title
    job.duration_sec = round(result.duration_sec, 3)
    job.width = result.width
    job.height = result.height
    job.fps = result.fps
    job.updated_at = utcnow()
    ctx.db.commit()

    minutes, seconds = divmod(int(result.duration_sec), 60)
    summary = f"Ready: {result.width}x{result.height} at {result.fps:.0f} fps, {minutes}:{seconds:02d}"
    return {
        "path": "source.mp4" if result.path.name == "source.mp4" else result.path.name,
        "title": result.title,
        "duration_sec": round(result.duration_sec, 3),
        "width": result.width,
        "height": result.height,
        "fps": result.fps,
        "summary": summary,
    }
