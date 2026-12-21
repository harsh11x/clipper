"""Upload ingest provider. The file is already saved as source.<ext> by the API.

Also holds the 1080p source cap helpers used by both ingest providers, so no
source video above 1080p is ever kept for transcription or rendering.
"""

from __future__ import annotations

import logging
from pathlib import Path

from ...core import storage
from ...core.media import MediaError, last_error_line, probe_media, run_ffmpeg
from ...core.security import upload_extension
from ..base import PermanentError, StageContext
from .provider import IngestResult, ProgressFn, register_provider

log = logging.getLogger(__name__)

MAX_HEIGHT = 1080
MAX_WIDTH = 1920  # 1080p landscape long side (16:9)


def needs_downscale(width: int, height: int, *, max_height: int = MAX_HEIGHT) -> bool:
    """True when the video is above the 1080p cap (landscape or portrait)."""
    if width <= 0 or height <= 0:
        return False
    max_width = int(round(max_height * 16 / 9))
    return max(width, height) > max_width or min(width, height) > max_height


def capped_size(width: int, height: int, *, max_height: int = MAX_HEIGHT) -> tuple[int, int]:
    """Target size that fits inside the 1080p cap, keeping the aspect ratio (even numbers)."""
    max_width = int(round(max_height * 16 / 9))
    scale = min(1.0, max_width / max(1, max(width, height)), max_height / max(1, min(width, height)))
    w = max(2, int(width * scale) // 2 * 2)
    h = max(2, int(height * scale) // 2 * 2)
    return w, h


def downscale_video(path: Path, width: int, height: int, *, max_height: int = MAX_HEIGHT) -> None:
    """Re-encode a video in place so it fits inside the 1080p cap."""
    target_w, target_h = capped_size(width, height, max_height=max_height)
    tmp = path.with_name(path.stem + ".cap.mp4")
    proc = run_ffmpeg([
        "-i", str(path),
        "-vf", f"scale={target_w}:{target_h}:flags=lanczos",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        str(tmp),
    ])
    if proc.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        detail = last_error_line(proc.stderr, "FFmpeg failed")
        raise PermanentError(f"The video could not be scaled down to 1080p: {detail}")
    tmp.replace(path)


class UploadProvider:
    name = "upload"

    def fetch(self, ctx: StageContext, dest_dir: Path, on_progress: ProgressFn) -> IngestResult:
        source = self.find_source(ctx.job_dir)
        if source is None and ctx.job.source_blob_url:
            # Vercel: the browser uploaded the file straight to Blob; fetch it to the local job folder.
            try:
                ext = upload_extension(ctx.job.source_filename or "video.mp4")
            except ValueError:
                ext = ".mp4"
            dest = ctx.job_dir / f"source{ext}"
            on_progress(0.1, "Fetching your uploaded video from cloud storage…")
            try:
                found = storage.download(ctx.job.source_blob_url, dest)
            except storage.StorageError as exc:
                raise PermanentError(f"The uploaded video could not be downloaded: {exc}") from exc
            if not found:
                raise PermanentError("The uploaded video was not found in cloud storage. Upload it again.")
            source = dest
        if source is None:
            raise PermanentError("The uploaded file is missing.")
        on_progress(0.5, "Checking the uploaded file…")
        try:
            info = probe_media(source)
        except MediaError as exc:
            raise PermanentError(f"The uploaded file is not a valid video: {exc}") from exc
        if info.duration_sec <= 0:
            raise PermanentError("The uploaded video has no readable duration.")
        if not info.has_audio:
            raise PermanentError("The uploaded video has no audio track, so it cannot be transcribed.")
        title = Path(ctx.job.source_filename or source.name).stem.replace("_", " ").strip() or None
        max_height = int(ctx.settings.max_download_height or MAX_HEIGHT)
        if needs_downscale(info.width, info.height, max_height=max_height):
            target_w, target_h = capped_size(info.width, info.height, max_height=max_height)
            on_progress(0.6, f"Scaling the upload to {max_height}p max ({info.width}x{info.height} → {target_w}x{target_h})…")
            try:
                downscale_video(source, info.width, info.height, max_height=max_height)
                info = probe_media(source)
            except MediaError as exc:
                raise PermanentError(f"The uploaded video could not be scaled down: {exc}") from exc
        return IngestResult(
            path=source, title=title, duration_sec=info.duration_sec,
            width=info.width, height=info.height, fps=info.fps,
        )

    @staticmethod
    def find_source(job_dir: Path) -> Path | None:
        for p in sorted(job_dir.glob("source.*")):
            if p.suffix.lower() not in (".part", ".json", ".wav"):
                return p
        return None


register_provider(UploadProvider())
