"""Word-level transcription with faster-whisper.

The model is loaded once per worker process and reused. Audio is a 16 kHz mono WAV,
which keeps memory low even for 3+ hour videos.
"""

from __future__ import annotations

import gc
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from ...config import Settings
from ...core.media import MediaError, extract_audio_16k
from ...models import utcnow
from ..base import PermanentError, StageContext, TransientError
from ..ingest.upload import UploadProvider
from ..registry import register_stage

log = logging.getLogger(__name__)

_MODEL_CACHE: dict[tuple[str, str, str, int], Any] = {}
_MODEL_LOCK = threading.Lock()


def _load_model(settings: Settings):
    key = (settings.whisper_model, settings.whisper_device, settings.whisper_compute_type, settings.whisper_cpu_threads)
    with _MODEL_LOCK:
        if key not in _MODEL_CACHE:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:  # pragma: no cover
                raise PermanentError("faster-whisper is not installed on the worker.") from exc
            log.info("Loading Whisper model %s (%s/%s)", settings.whisper_model, settings.whisper_device, settings.whisper_compute_type)
            kwargs: dict[str, Any] = {
                "device": settings.whisper_device,
                "compute_type": settings.whisper_compute_type,
            }
            if settings.whisper_cpu_threads > 0:
                kwargs["cpu_threads"] = settings.whisper_cpu_threads
            try:
                _MODEL_CACHE[key] = WhisperModel(settings.whisper_model, **kwargs)
            except Exception as exc:
                raise PermanentError(
                    f"Could not load the Whisper model '{settings.whisper_model}': {exc}. "
                    "Check WHISPER_MODEL and the worker's internet access for the first download."
                ) from exc
        return _MODEL_CACHE[key]


def unload_models() -> None:
    """Free model memory (used by tests and after very large jobs)."""
    with _MODEL_LOCK:
        for model in _MODEL_CACHE.values():
            try:
                model.unload_model()  # type: ignore[attr-defined]
            except Exception:
                pass
        _MODEL_CACHE.clear()
        gc.collect()


def _fmt_time(sec: float) -> str:
    sec = max(0, int(sec))
    return f"{sec // 60}:{sec % 60:02d}"


def _write_json_atomic(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


@register_stage("transcribe")
def transcribe_stage(ctx: StageContext) -> dict:
    job = ctx.job
    source = ctx.job_dir / "source.mp4"
    if not source.exists():
        found = UploadProvider.find_source(ctx.job_dir)
        if found is None:
            raise PermanentError("The video file is missing. Re-run the download stage.")
        source = found
    duration = float(job.duration_sec or 0.0)

    # 1) Audio extraction (0 -> 0.1)
    ctx.progress(0.02, "Extracting audio…", force=True)
    wav = ctx.work_dir / "audio.wav"
    try:
        extract_audio_16k(source, wav)
    except MediaError as exc:
        text = str(exc)
        if "does not contain any stream" in text or "Stream map" in text or "matches no streams" in text:
            raise PermanentError("This video has no audio track, so it cannot be transcribed.") from exc
        raise PermanentError(text) from exc
    ctx.progress(0.1, "Loading the speech model…", force=True)

    # 2) Transcribe (0.1 -> 0.98)
    model = _load_model(ctx.settings)
    started = time.monotonic()
    try:
        segments_iter, info = model.transcribe(
            str(wav),
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500, "speech_pad_ms": 200},
            beam_size=5,
            condition_on_previous_text=False,
            temperature=[0.0, 0.2, 0.4],
        )
    except Exception as exc:
        msg = str(exc).lower()
        if "no such file" in msg or "invalid data" in msg:
            raise PermanentError("The audio file could not be read for transcription.") from exc
        raise TransientError(f"Transcription could not start: {exc}") from exc

    if duration <= 0:
        duration = float(getattr(info, "duration", 0.0) or 0.0)

    language = getattr(info, "language", None) or "unknown"
    lang_prob = float(getattr(info, "language_probability", 0.0) or 0.0)
    segments_out: list[dict[str, Any]] = []
    last_report = 0.0
    for seg in segments_iter:
        words = []
        for w in (seg.words or []):
            word = (w.word or "").strip()
            if not word:
                continue
            words.append({
                "start": round(float(w.start), 3),
                "end": round(float(w.end), 3),
                "word": word,
                "prob": round(float(w.probability), 3) if w.probability is not None else None,
            })
        text = (seg.text or "").strip()
        if not text and not words:
            continue
        segments_out.append({
            "id": int(seg.id),
            "start": round(float(seg.start), 3),
            "end": round(float(seg.end), 3),
            "text": text,
            "words": words,
            "speaker": None,  # speaker labels are added by diarization (later milestone)
        })
        now = time.monotonic()
        if now - last_report >= 0.8:
            last_report = now
            frac = min(1.0, float(seg.end) / duration) if duration > 0 else 0.0
            ctx.progress(0.1 + 0.88 * frac, f"Transcribing… {frac * 100:.0f}% ({_fmt_time(seg.end)} of {_fmt_time(duration)})")

    if not segments_out:
        raise PermanentError(
            "No speech was found in this video. ClipForge needs talking (or singing with words) to make highlights."
        )

    word_count = sum(len(s["words"]) for s in segments_out)
    transcript = {
        "job_id": ctx.job_id,
        "language": language,
        "language_probability": round(lang_prob, 3),
        "duration": round(duration, 3),
        "model": ctx.settings.whisper_model,
        "generated_at": utcnow().isoformat(),
        "segments": segments_out,
        "text": " ".join(s["text"] for s in segments_out),
        "word_count": word_count,
    }
    transcript_path = ctx.job_dir / "transcript.json"
    _write_json_atomic(transcript_path, transcript)

    elapsed = time.monotonic() - started
    ctx.progress(0.99, "Saving transcript…", force=True)
    summary = f"{len(segments_out)} segments, {word_count} words, language: {language} ({elapsed:.0f}s)"
    log.info("Transcription done for job %s: %s", ctx.job_id, summary)
    return {
        "path": "transcript.json",
        "language": language,
        "segment_count": len(segments_out),
        "word_count": word_count,
        "duration_sec": round(duration, 3),
        "summary": summary,
    }
