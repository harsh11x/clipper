"""Highlights stage: find the best moments and turn them into Clip rows."""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from typing import Any

from sqlalchemy import delete

from ...core.media import MediaError, extract_audio_16k
from ...models import Clip, utcnow
from ..base import PermanentError, StageContext
from ..ingest.upload import UploadProvider
from ..registry import register_stage
from .llm import LLMScorer
from .selector import (
    build_candidates,
    build_units,
    fill_metadata,
    heuristic_scores,
    pick_mood,
    select_clips,
    total_score,
)
from .signals import analyze_audio, detect_scene_changes

log = logging.getLogger(__name__)


def _find_source(job_dir: Path) -> Path | None:
    source = job_dir / "source.mp4"
    if source.exists():
        return source
    return UploadProvider.find_source(job_dir)


@register_stage("highlights")
def highlights_stage(ctx: StageContext) -> dict:
    job = ctx.job
    options = job.options or {}
    min_sec = float(options.get("min_clip_sec", 20))
    max_sec = float(options.get("max_clip_sec", 60))
    num_clips = int(options.get("num_clips", 8))

    transcript_path = ctx.job_dir / "transcript.json"
    if not transcript_path.exists():
        raise PermanentError("The transcript is missing. Re-run the transcribe stage.")
    transcript = json.loads(transcript_path.read_text(encoding="utf-8"))
    segments = transcript.get("segments") or []
    if not segments:
        raise PermanentError("The transcript has no speech segments.")
    source_duration = float(job.duration_sec or transcript.get("duration") or 0.0)
    if source_duration <= 0:
        source_duration = float(segments[-1].get("end", 0.0))

    # 1) Sentences and candidate windows (0 -> 0.1)
    ctx.progress(0.03, "Reading the transcript…", force=True)
    units = build_units(segments)
    if not units:
        raise PermanentError("No sentences were found in the transcript.")
    candidates = build_candidates(units, source_duration, min_sec, max_sec)
    if not candidates:
        raise PermanentError(
            "This video is too short to make a clip from. Try a longer video or a shorter minimum clip length."
        )

    # 2) Audio energy + laugh heuristic (0.1 -> 0.3)
    source = _find_source(ctx.job_dir)
    audio: dict[str, Any] = {}
    scene_times: list[float] = []
    if source is not None:
        ctx.progress(0.1, "Listening for energy peaks and laughter…", force=True)
        wav = ctx.work_dir / "audio.wav"
        try:
            extract_audio_16k(source, wav)
            audio = analyze_audio(wav)
            wav.unlink(missing_ok=True)
        except MediaError as exc:
            log.warning("Audio analysis failed for job %s: %s", ctx.job_id, exc)
        ctx.progress(0.2, "Looking for scene changes…", force=True)
        scene_times = detect_scene_changes(source, source_duration)
    ctx.progress(0.32, "Scoring moments…", force=True)

    # 3) Heuristic scores for every candidate
    for cand in candidates:
        cand.scores = heuristic_scores(cand, audio=audio, scene_times=scene_times)
        cand.score = total_score(cand.scores)
        cand.hook = ""
        cand.mood = ""  # filled after ranking so LLM can override
        fill_metadata(cand)

    # 4) Optional LLM scoring on the top candidates
    llm_used = 0
    if ctx.settings.anthropic_api_key:
        top_n = ctx.settings.llm_max_candidates
        pool = sorted(candidates, key=lambda c: -c.score)[:top_n]
        ctx.progress(0.4, f"Asking the AI editor to score {len(pool)} moments…", force=True)
        try:
            scorer = LLMScorer(ctx.settings)
            llm_used = scorer.score(pool)
        except Exception as exc:  # missing SDK, bad key, etc. -> heuristic only
            log.warning("LLM scoring is unavailable: %s", exc)
        ctx.progress(0.75, "Choosing the best clips…", force=True)
    else:
        ctx.progress(0.6, "Choosing the best clips…", force=True)

    for cand in candidates:
        if not cand.mood:
            cand.mood = pick_mood(cand.scores, cand.text)
        fill_metadata(cand)

    # 5) Selection
    selected = select_clips(candidates, num_clips)
    if not selected:
        raise PermanentError("No usable highlight was found in this video.")

    # 6) Save clips (idempotent: replace earlier clips for this job)
    clips_dir = ctx.job_dir / "clips"
    shutil.rmtree(clips_dir, ignore_errors=True)
    for name in ("reframe", "edit", "captions"):
        shutil.rmtree(ctx.job_dir / name, ignore_errors=True)
    (ctx.job_dir / "clips.zip").unlink(missing_ok=True)
    ctx.db.execute(delete(Clip).where(Clip.job_id == ctx.job_id))
    ctx.db.flush()

    now = utcnow()
    rows: list[Clip] = []
    for idx, cand in enumerate(selected):
        row = Clip(
            job_id=ctx.job_id,
            index=idx,
            title=cand.title,
            description=cand.description,
            hashtags=list(cand.hashtags),
            hook=cand.hook,
            mood=cand.mood,
            score=cand.score,
            scores={k: float(v) for k, v in cand.scores.items()},
            start_sec=cand.start,
            end_sec=cand.end,
            duration_sec=round(cand.end - cand.start, 3),
            status="pending",
            created_at=now,
            updated_at=now,
        )
        ctx.db.add(row)
        rows.append(row)
    ctx.db.commit()
    for row in rows:
        ctx.db.refresh(row)

    clips_payload = [
        {
            "id": row.id,
            "index": row.index,
            "title": row.title,
            "description": row.description,
            "hashtags": row.hashtags,
            "hook": row.hook,
            "mood": row.mood,
            "score": row.score,
            "scores": row.scores,
            "start_sec": row.start_sec,
            "end_sec": row.end_sec,
            "duration_sec": row.duration_sec,
            "source": "llm" if llm_used else "heuristic",
        }
        for row in rows
    ]
    (ctx.job_dir / "clips.json").write_text(json.dumps({"clips": clips_payload}, ensure_ascii=False, indent=2), encoding="utf-8")

    ctx.progress(0.98, "Saving clips…", force=True)
    mode = f"AI scored {llm_used} of {len(selected)}" if llm_used else "heuristic scoring"
    summary = f"{len(rows)} clip{'s' if len(rows) != 1 else ''} selected from {len(candidates)} candidates ({mode})"
    log.info("Highlights done for job %s: %s", ctx.job_id, summary)
    return {
        "path": "clips.json",
        "clip_ids": [row.id for row in rows],
        "clip_count": len(rows),
        "candidate_count": len(candidates),
        "llm_scored": llm_used,
        "scene_changes": len(scene_times),
        "laugh_moments": len(audio.get("laugh_times") or []),
        "summary": summary,
    }
