"""Render stage: captions, cuts, reframing, music and FFmpeg encode for every clip, then a ZIP."""

from __future__ import annotations

import json
import logging
import shutil
import zipfile
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ...core.media import MediaError, probe_media
from ...models import Clip, MusicTrack, utcnow
from ...schemas import OUTPUT_SIZES
from ..base import ClipForgeError, PermanentError, StageContext
from ..ingest.upload import UploadProvider
from ..registry import register_stage
from .captions import CaptionComposer, map_words_to_edited_timeline
from .music import choose_track, ensure_demo_music, localize_tracks
from .renderer import ClipRenderSpec, make_thumbnail, render_clip
from .sfx import ensure_sfx

log = logging.getLogger(__name__)


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_zip(job_dir: Path, clips: list[Clip]) -> Path:
    zip_path = job_dir / "clips.zip"
    tmp = job_dir / "clips.zip.tmp"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
        for clip in clips:
            if clip.status != "rendered" or not clip.video_path:
                continue
            video = job_dir / clip.video_path
            if not video.exists():
                continue
            base = f"clip-{clip.index + 1:02d}"
            zf.write(video, f"{base}.mp4")
            if clip.thumb_path and (job_dir / clip.thumb_path).exists():
                zf.write(job_dir / clip.thumb_path, f"{base}.jpg")
            lines = [
                f"Title: {clip.title}",
                "",
                clip.description,
                "",
                " ".join(clip.hashtags or []),
            ]
            if clip.music_title:
                lines += ["", f"Music: {clip.music_title}"]
            zf.writestr(f"{base}.txt", "\n".join(lines).strip() + "\n")
    tmp.replace(zip_path)
    return zip_path


@register_stage("render")
def render_stage(ctx: StageContext) -> dict:
    settings = ctx.settings
    job = ctx.job
    options = job.options or {}
    aspect = str(options.get("aspect_ratio", "9:16"))
    style = str(options.get("caption_style", "hormozi"))
    music_enabled = bool(options.get("music_enabled", True))
    out_w, out_h = OUTPUT_SIZES.get(aspect, OUTPUT_SIZES["9:16"])

    source = ctx.job_dir / "source.mp4"
    if not source.exists():
        found = UploadProvider.find_source(ctx.job_dir)
        if found is None:
            raise PermanentError("The source video is missing. Re-run the download stage.")
        source = found
    try:
        info = probe_media(source)
    except MediaError as exc:
        raise PermanentError(f"The source video cannot be read: {exc}") from exc

    transcript_path = ctx.job_dir / "transcript.json"
    if not transcript_path.exists():
        raise PermanentError("The transcript is missing. Re-run the transcribe stage.")
    segments = _read_json(transcript_path).get("segments") or []

    clips = list(ctx.db.scalars(select(Clip).where(Clip.job_id == ctx.job_id).order_by(Clip.index)))
    if not clips:
        raise PermanentError("No clips were found. Re-run the highlights stage.")

    clips_dir = ctx.job_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    sfx_path = ensure_sfx(settings) if settings.data_dir else None

    # Music library: add demo tracks when the library is empty.
    if music_enabled:
        ensure_demo_music(ctx.db, settings)
    tracks = list(ctx.db.scalars(select(MusicTrack))) if music_enabled else []
    if tracks:
        localize_tracks(settings, tracks)
    used_track_ids: set[str] = set()

    rendered = 0
    failed: list[str] = []
    for i, clip in enumerate(clips):
        base_progress = 0.02 + 0.9 * (i / len(clips))
        video_rel = f"clips/clip-{clip.index + 1:02d}.mp4"
        thumb_rel = f"clips/clip-{clip.index + 1:02d}.jpg"
        video_path = ctx.job_dir / video_rel
        thumb_path = ctx.job_dir / thumb_rel
        try:
            ctx.progress(base_progress, f"Rendering clip {i + 1} of {len(clips)}: {clip.title[:40]}…")
            if clip.status == "rendered" and clip.video_path and (ctx.job_dir / clip.video_path).exists():
                rendered += 1
                used_track_ids.add(clip.music_track_id or "")
                continue

            reframe = {}
            reframe_path = ctx.job_dir / "reframe" / f"{clip.id}.json"
            if reframe_path.exists():
                reframe = _read_json(reframe_path)
            points = [(float(t), float(cx), float(cy)) for t, cx, cy in (reframe.get("points") or [])]

            edit = {}
            edit_path = ctx.job_dir / "edit" / f"{clip.id}.json"
            if edit_path.exists():
                edit = _read_json(edit_path)
            keeps = edit.get("keeps") or [[0.0, float(clip.duration_sec)]]
            zoom_cues = edit.get("zoom_cues") or []
            sfx_times = [float(c.get("time", 0.0)) for c in (edit.get("sfx") or []) if c.get("kind") == "whoosh"]
            edited_dur = float(edit.get("edited_duration") or clip.duration_sec)

            words = map_words_to_edited_timeline(segments, clip.start_sec, clip.end_sec, keeps)
            composer = CaptionComposer(words, style, out_w, out_h, fps=settings.render_fps)

            track = None
            if music_enabled and tracks:
                energy_target = 4 if clip.mood == "energetic" else 3 if clip.mood in ("funny", "inspiring") else 2
                track = choose_track(tracks, clip.mood, energy_target=energy_target, used_ids=used_track_ids)
                if track is not None:
                    track_file = settings.music_dir / track.filename
                    if not track_file.exists():
                        track = None
            music_path = (settings.music_dir / track.filename) if track is not None else None
            if track is not None:
                used_track_ids.add(track.id)

            spec = ClipRenderSpec(
                source=source,
                output=video_path,
                clip_start=clip.start_sec,
                clip_duration=clip.duration_sec,
                keeps=keeps,
                points=points,
                zoom_cues=zoom_cues,
                sfx_times=sfx_times,
                aspect_ratio=aspect,
                style=style,
                fps=settings.render_fps,
                crf=settings.render_crf,
                preset=settings.render_preset,
                music_path=music_path,
                music_volume=settings.music_volume,
                sfx_path=sfx_path,
                source_has_audio=info.has_audio,
                source_size=(info.width, info.height),
            )
            render_clip(spec, composer, (info.width, info.height))
            make_thumbnail(video_path, thumb_path, edited_dur)
            clip.status = "rendered"
            clip.error = None
            clip.video_path = video_rel
            clip.thumb_path = thumb_rel
            clip.width = out_w
            clip.height = out_h
            clip.music_track_id = track.id if track is not None else None
            clip.music_title = (f"{track.title} — {track.artist}".strip(" —") if track is not None else None)
            clip.updated_at = utcnow()
            ctx.db.commit()
            rendered += 1
        except (MediaError, ClipForgeError) as exc:
            ctx.db.rollback()
            clip = ctx.db.get(Clip, clip.id)  # type: ignore[assignment]
            clip.status = "failed"
            clip.error = exc.message if isinstance(exc, ClipForgeError) else str(exc)
            clip.updated_at = utcnow()
            ctx.db.commit()
            failed.append(f"Clip {i + 1}: {clip.error}")
            log.warning("Clip %s (%s) failed: %s", clip.id, clip.title, clip.error)
        except Exception as exc:  # noqa: BLE001 - one bad clip must not stop the rest
            ctx.db.rollback()
            log.exception("Unexpected error rendering clip %s", clip.id)
            clip = ctx.db.get(Clip, clip.id)  # type: ignore[assignment]
            clip.status = "failed"
            clip.error = f"Unexpected error: {exc}"
            clip.updated_at = utcnow()
            ctx.db.commit()
            failed.append(f"Clip {i + 1}: {clip.error}")

    if rendered == 0:
        raise PermanentError(failed[0] if failed else "No clip could be rendered.")

    ctx.progress(0.95, "Packing the results…")
    final_clips = list(ctx.db.scalars(select(Clip).where(Clip.job_id == ctx.job_id).order_by(Clip.index)))
    zip_path = _write_zip(ctx.job_dir, final_clips)
    ctx.progress(0.99, "Done.", force=True)
    # Remove the stage's temporary folder (it was only used for the old audio path).
    shutil.rmtree(ctx.work_dir, ignore_errors=True)

    summary = f"{rendered} of {len(clips)} clips ready" + (f" ({len(failed)} failed)" if failed else "")
    log.info("Render done for job %s: %s", ctx.job_id, summary)
    return {
        "rendered": rendered,
        "failed": len(failed),
        "failed_messages": failed[:5],
        "zip": zip_path.name,
        "zip_bytes": zip_path.stat().st_size,
        "summary": summary,
    }
