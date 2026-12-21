"""FFmpeg / FFprobe helpers."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path


class MediaError(RuntimeError):
    pass


@dataclass(frozen=True)
class MediaInfo:
    duration_sec: float
    width: int
    height: int
    fps: float
    video_codec: str | None
    audio_codec: str | None
    has_audio: bool


def _parse_fps(value: str | None) -> float:
    if not value or value in ("0/0", "N/A"):
        return 0.0
    try:
        return round(float(Fraction(value)), 3)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe_media(path: Path) -> MediaInfo:
    """Read basic stream info with ffprobe."""
    if not path.exists() or path.stat().st_size == 0:
        raise MediaError("The media file is missing or empty.")
    cmd = [
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise MediaError(f"FFprobe could not read the file: {tail[0]}")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("FFprobe returned invalid data.") from exc

    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise MediaError("No video stream found in this file.")

    duration = 0.0
    for candidate in (data.get("format", {}).get("duration"), video.get("duration")):
        try:
            duration = float(candidate)
            if duration > 0:
                break
        except (TypeError, ValueError):
            continue

    fps = _parse_fps(video.get("avg_frame_rate")) or _parse_fps(video.get("r_frame_rate"))
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    # Respect rotation metadata for display dimensions.
    rotation = 0
    for side in video.get("side_data_list", []) or []:
        try:
            rotation = int(side.get("rotation", 0))
        except (TypeError, ValueError):
            pass
    if abs(rotation) in (90, 270):
        width, height = height, width

    return MediaInfo(
        duration_sec=duration,
        width=width,
        height=height,
        fps=fps,
        video_codec=video.get("codec_name"),
        audio_codec=audio.get("codec_name") if audio else None,
        has_audio=audio is not None,
    )


def _probe_audio_duration_mutagen(path: Path) -> float:
    """Read an audio file's duration without FFmpeg (the Vercel API function has no ffprobe)."""
    try:
        from mutagen import File as MutagenFile
    except ImportError as exc:  # pragma: no cover - mutagen is a declared dependency
        raise MediaError("FFprobe is not available to read this audio file.") from exc
    try:
        audio = MutagenFile(str(path))
    except Exception as exc:  # mutagen raises several error types for bad files
        raise MediaError("FFprobe could not read this audio file.") from exc
    info = getattr(audio, "info", None) if audio is not None else None
    duration = float(getattr(info, "length", 0.0) or 0.0)
    if duration <= 0:
        raise MediaError("This file is not valid audio or has no audio stream.")
    return duration


def probe_audio_duration(path: Path) -> float:
    """Duration in seconds of any audio file. Uses ffprobe, or mutagen when ffprobe is missing."""
    if not path.exists() or path.stat().st_size == 0:
        raise MediaError("The audio file is missing or empty.")
    cmd = ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        return _probe_audio_duration_mutagen(path)
    if proc.returncode != 0:
        raise MediaError("FFprobe could not read this audio file.")
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError("FFprobe returned invalid data.") from exc
    streams = data.get("streams") or []
    if not any(s.get("codec_type") == "audio" for s in streams):
        raise MediaError("This file has no audio stream.")
    try:
        duration = float(data.get("format", {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise MediaError("The audio file has no readable duration.")
    return duration


def run_ffmpeg(args: list[str], *, timeout: float | None = None) -> subprocess.CompletedProcess[str]:
    """Run FFmpeg with the shared quiet flags. Returns the finished process."""
    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin", *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise MediaError("FFmpeg took too long and was stopped.") from exc


def last_error_line(stderr: str, fallback: str = "unknown error") -> str:
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    return lines[-1][:300] if lines else fallback


def extract_audio_16k(source: Path, dest: Path) -> None:
    """Extract mono 16 kHz PCM WAV. Whisper only needs this, so memory stays low."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-i", str(source), "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or "").strip().splitlines()[-1:] or ["unknown error"]
        raise MediaError(f"FFmpeg could not extract audio: {tail[0]}")
