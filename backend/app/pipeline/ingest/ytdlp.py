"""yt-dlp ingest provider: best video up to 1080p + best audio, merged to MP4 by FFmpeg."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
from collections import deque
from pathlib import Path

from ...core.media import MediaError, probe_media
from ..base import PermanentError, StageContext, TransientError
from .provider import IngestResult, ProgressFn, register_provider
from .upload import needs_downscale, downscale_video

log = logging.getLogger(__name__)

_PROGRESS_RE = re.compile(r"^CFPROG\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)")
_META_RE = re.compile(r"^CFMETA\s+(.*)$")

# Order matters: first match wins.
_ERROR_PATTERNS: list[tuple[re.Pattern[str], str, bool]] = [
    (re.compile(r"private video", re.I), "This video is private. Use a public video link.", False),
    (re.compile(r"sign in to confirm your age|age[- ]restricted", re.I), "This video is age-restricted and cannot be downloaded without signing in.", False),
    (re.compile(r"sign in to confirm (you.?re|that you.?re) not a bot", re.I), "YouTube asked for a sign-in check (bot check) from this network. Try again later, use a different link, or upload the file.", True),
    (re.compile(r"members[- ]only", re.I), "This video is members-only and cannot be downloaded.", False),
    (re.compile(r"video unavailable|not available in your country|has been removed|no longer available|account associated with this video has been terminated", re.I), "This video is not available.", False),
    (re.compile(r"unsupported url", re.I), "This link is not supported by the downloader.", False),
    (re.compile(r"copyright", re.I), "This video is blocked for copyright reasons.", False),
    (re.compile(r"live event will begin|premieres in|is not live yet", re.I), "This video has not started yet.", False),
    (re.compile(r"unable to download|timed out|timeout|connection (refused|reset)|temporary failure|network is unreachable|http error 5\d\d|rate[- ]limit|too many requests", re.I), "The download failed because of a network problem.", True),
    (re.compile(r"requested format is not available", re.I), "No downloadable video at 1080p or lower was found for this link.", False),
]

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".vtt", ".srt", ".description", ".json", ".part", ".ytdl"}


def _js_runtime_args() -> list[str]:
    """YouTube needs a JavaScript runtime for full format support. Use the first one available."""
    for runtime in ("deno", "node", "bun"):
        path = shutil.which(runtime)
        if path:
            return ["--js-runtimes", f"{runtime}:{path}"]
    return []


def classify_error(lines: list[str]) -> tuple[str, bool]:
    """Map yt-dlp output to a clear user message and a retry flag."""
    text = "\n".join(lines)
    for pattern, message, retryable in _ERROR_PATTERNS:
        if pattern.search(text):
            return message, retryable
    last = next((ln.strip() for ln in reversed(lines) if ln.strip()), "The download failed.")
    last = re.sub(r"^ERROR:\s*", "", last)[:300]
    return f"The download failed: {last}", False


def _fmt_mb(value: float) -> str:
    return f"{value / (1024 * 1024):.1f} MB"


def format_selector(max_height: int = 1080) -> str:
    """yt-dlp format string capped at 1080p. Never picks a format above the cap.

    Covers landscape (height <= 1080) and portrait (width <= 1080, e.g. 1080x1920).
    """
    h = int(max_height)
    return (
        f"bv*[height<={h}]+ba/b[height<={h}]/"
        f"bv*[width<={h}]+ba/b[width<={h}]"
    )


class YtDlpProvider:
    name = "url"

    def fetch(self, ctx: StageContext, dest_dir: Path, on_progress: ProgressFn) -> IngestResult:
        url = ctx.job.source_url
        if not url:
            raise PermanentError("This job has no source URL.")
        dest_dir.mkdir(parents=True, exist_ok=True)
        max_height = int(ctx.settings.max_download_height or 1080)
        # Resume support: leftover .part files from an earlier attempt are reused by yt-dlp.
        cmd = [
            sys.executable, "-u", "-m", "yt_dlp",
            "--no-playlist", "--newline", "--no-color", "--no-warnings",
            "--no-simulate", "--restrict-filenames",
            "--merge-output-format", "mp4",
            "-f", format_selector(max_height),
            "--retries", "3", "--fragment-retries", "3", "--socket-timeout", "30",
            "--progress-template",
            "download:CFPROG %(progress.downloaded_bytes)s %(progress.total_bytes)s %(progress.total_bytes_estimate)s %(progress.speed)s",
            "--print", "before_dl:CFMETA %(title)s",
            *_js_runtime_args(),
            "-o", str(dest_dir / "source.%(ext)s"),
            "--", url,
        ]
        log.info("yt-dlp start for job %s", ctx.job_id)
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1, errors="replace",
        )
        tail: deque[str] = deque(maxlen=60)
        title: str | None = None
        last_pct = -1.0
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                line = raw.rstrip("\n")
                m = _PROGRESS_RE.match(line)
                if m:
                    dl_s, total_s, est_s, speed_s = m.groups()
                    downloaded = _to_float(dl_s) or 0.0
                    total = _to_float(total_s) or _to_float(est_s) or 0.0
                    speed = _to_float(speed_s) or 0.0
                    if total > 0:
                        frac = max(0.0, min(1.0, downloaded / total))
                        pct = frac * 0.9
                        if pct - last_pct >= 0.005 or frac >= 1.0:
                            last_pct = pct
                            msg = f"Downloading video… {frac * 100:.0f}% ({_fmt_mb(downloaded)} / {_fmt_mb(total)})"
                            if speed > 0:
                                msg += f" at {_fmt_mb(speed)}/s"
                            on_progress(0.02 + pct, msg)
                    else:
                        on_progress(0.3, f"Downloading video… {_fmt_mb(downloaded)} so far")
                    continue
                m = _META_RE.match(line)
                if m:
                    title = m.group(1).strip() or None
                    continue
                if line.strip():
                    if not line.startswith("[download]"):
                        tail.append(line)
                if line.startswith("[Merger]") or line.startswith("[VideoRemuxer]") or line.startswith("[VideoConvertor]"):
                    on_progress(0.92, "Merging video and audio with FFmpeg…")
            rc = proc.wait()
        except BaseException:
            proc.kill()
            raise

        if rc != 0:
            lines = list(tail) + [ln for ln in tail if ln]
            detail = classify_error(lines)
            log.warning("yt-dlp failed for job %s (rc=%s): %s", ctx.job_id, rc, " | ".join(lines[-5:]))
            if detail[1]:
                raise TransientError(detail[0])
            raise PermanentError(detail[0])

        on_progress(0.95, "Checking the downloaded file…")
        output = self._find_output(dest_dir)
        try:
            info = probe_media(output)
        except MediaError as exc:
            raise PermanentError(f"The downloaded file is not a valid video: {exc}") from exc
        if info.duration_sec <= 0:
            raise PermanentError("The downloaded video has no readable duration.")
        final = dest_dir / "source.mp4"
        if output.resolve() != final.resolve():
            output.replace(final)
        self._cleanup_side_files(dest_dir)
        # Last line of defence: never keep a source above the 1080p cap (all formats above are already excluded).
        if needs_downscale(info.width, info.height, max_height=max_height):
            on_progress(0.96, "Scaling the video down to 1080p…")
            downscale_video(final, info.width, info.height, max_height=max_height)
            info = probe_media(final)
        return IngestResult(
            path=final, title=title, duration_sec=info.duration_sec,
            width=info.width, height=info.height, fps=info.fps,
        )

    @staticmethod
    def _find_output(dest_dir: Path) -> Path:
        candidates = [
            p for p in dest_dir.glob("source.*")
            if p.suffix.lower() not in _IMAGE_EXTS and not p.name.endswith(".part")
        ]
        if not candidates:
            raise PermanentError("The download finished but no video file was found.")
        # Prefer the largest file (merged video).
        return max(candidates, key=lambda p: p.stat().st_size)

    @staticmethod
    def _cleanup_side_files(dest_dir: Path) -> None:
        for p in dest_dir.iterdir():
            if p.name == "source.mp4":
                continue
            if p.is_file():
                p.unlink(missing_ok=True)


def _to_float(value: str) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


register_provider(YtDlpProvider())
