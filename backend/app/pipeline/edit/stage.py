"""Edit stage: tighten each clip (cut long pauses and filler words), plan punch-in zooms and SFX.

Output per clip (data/jobs/{id}/edit/{clip_id}.json):
  keeps:      [[start, end], ...] in clip-relative seconds (original clip timeline, before trimming)
  zoom_cues:  [{start, end, zoom}] in the same timeline (used by the reframe zoompan step)
  sfx:        [{time, kind}] on the edited timeline (after cuts)
  edited_duration: total length after cuts
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ...models import Clip
from ..base import PermanentError, StageContext
from ..highlights.selector import FILLER_WORDS, clean_word
from ..registry import register_stage

log = logging.getLogger(__name__)

SILENCE_CUT_SEC = 0.9      # remove pauses longer than this
PAUSE_KEEP_SEC = 0.14      # keep this much air on both sides of the pause
EDGE_PAD_START = 0.12
EDGE_PAD_END = 0.30
MIN_KEEP_SEC = 0.12
MIN_EDITED_SEC = 6.0       # if edits would make the clip shorter than this, keep the whole clip
MAX_REMOVED_FRACTION = 0.45


def _words_in_window(segments: list[dict[str, Any]], start: float, end: float) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for seg in segments:
        for w in seg.get("words") or []:
            ws = float(w["start"])
            we = float(w["end"])
            mid = (ws + we) / 2.0
            if mid < start - 0.05 or mid > end + 0.05:
                continue
            words.append({"start": max(0.0, ws - start), "end": max(0.0, we - start), "word": w.get("word", ""), "prob": w.get("prob")})
    words.sort(key=lambda w: w["start"])
    return words


def _merge_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((a, b))
    return merged


def _complement(cuts: list[tuple[float, float]], lo: float, hi: float) -> list[tuple[float, float]]:
    keeps: list[tuple[float, float]] = []
    cursor = lo
    for a, b in cuts:
        if b <= lo or a >= hi:
            continue
        a = max(lo, a)
        b = min(hi, b)
        if a - cursor > MIN_KEEP_SEC:
            keeps.append((cursor, a))
        cursor = max(cursor, b)
    if hi - cursor > MIN_KEEP_SEC:
        keeps.append((cursor, hi))
    return keeps


def plan_edit(
    words: list[dict[str, Any]],
    clip_duration: float,
    *,
    silence_cut: float = SILENCE_CUT_SEC,
    pause_keep: float = PAUSE_KEEP_SEC,
) -> dict[str, Any]:
    """Compute keep segments, zoom cues and SFX cues for one clip (clip-relative time)."""
    clip_duration = max(0.1, float(clip_duration))
    if not words:
        return {
            "keeps": [[0.0, round(clip_duration, 3)]],
            "zoom_cues": [],
            "sfx": [],
            "edited_duration": round(clip_duration, 3),
            "removed_sec": 0.0,
        }

    lo = max(0.0, words[0]["start"] - EDGE_PAD_START)
    hi = min(clip_duration, words[-1]["end"] + EDGE_PAD_END)
    cuts: list[tuple[float, float]] = []

    # 1) Long pauses between words -> keep only pause_keep seconds of air.
    for prev, nxt in zip(words, words[1:]):
        gap = nxt["start"] - prev["end"]
        if gap > silence_cut:
            cuts.append((prev["end"] + pause_keep, nxt["start"] - pause_keep))

    # 2) Filler words ("um", "uh", ...) -> cut them out, but never the very first or last word.
    for idx, w in enumerate(words):
        token = clean_word(w.get("word", ""))
        if token in FILLER_WORDS and 0 < idx < len(words) - 1:
            pad = 0.03
            cuts.append((max(lo, w["start"] - pad), min(hi, w["end"] + pad)))

    cuts = _merge_intervals(cuts)
    keeps = _complement(cuts, lo, hi)
    edited = sum(b - a for a, b in keeps)
    removed = clip_duration - edited

    # Safety: do not turn a clip into a jump-cut mess.
    min_keep = min(MIN_EDITED_SEC, clip_duration * 0.5)
    if not keeps or edited < min_keep or removed > clip_duration * MAX_REMOVED_FRACTION:
        keeps = [(0.0, clip_duration)]
        edited = clip_duration
        removed = 0.0
        cuts = []

    keeps_rounded = [[round(a, 3), round(b, 3)] for a, b in keeps]

    # 3) Punch-in zooms at the start of kept segments after a jump cut (max 3 per clip).
    zoom_cues: list[dict[str, float]] = []
    sfx: list[dict[str, Any]] = []
    edited_cursor = 0.0
    for i, (a, b) in enumerate(keeps):
        seg_len = b - a
        if i > 0:
            gap = a - keeps[i - 1][1]
            if gap > 0.12:
                zoom_end = min(b, a + 2.8)
                if zoom_end - a > 0.8 and len(zoom_cues) < 3:
                    zoom_cues.append({"start": round(a, 3), "end": round(zoom_end, 3), "zoom": 1.12})
                if len(sfx) < 4:
                    sfx.append({"time": round(edited_cursor, 3), "kind": "whoosh"})
        edited_cursor += seg_len

    return {
        "keeps": keeps_rounded,
        "zoom_cues": zoom_cues,
        "sfx": sfx,
        "edited_duration": round(edited, 3),
        "removed_sec": round(removed, 3),
    }


@register_stage("edit")
def edit_stage(ctx: StageContext) -> dict:
    transcript_path = ctx.job_dir / "transcript.json"
    if not transcript_path.exists():
        raise PermanentError("The transcript is missing. Re-run the transcribe stage.")
    segments = json.loads(transcript_path.read_text(encoding="utf-8")).get("segments") or []
    clips = list(ctx.db.scalars(select(Clip).where(Clip.job_id == ctx.job_id).order_by(Clip.index)))
    if not clips:
        raise PermanentError("No clips were found. Re-run the highlights stage.")
    out_dir = ctx.job_dir / "edit"
    out_dir.mkdir(parents=True, exist_ok=True)

    total_removed = 0.0
    for i, clip in enumerate(clips):
        ctx.progress(0.05 + 0.9 * (i / len(clips)), f"Tightening clip {i + 1} of {len(clips)}…")
        words = _words_in_window(segments, clip.start_sec, clip.end_sec)
        plan = plan_edit(words, clip.duration_sec)
        total_removed += float(plan["removed_sec"])
        payload: dict[str, Any] = {"clip_id": clip.id, **plan}
        (out_dir / f"{clip.id}.json").write_text(json.dumps(payload), encoding="utf-8")

    ctx.progress(0.98, "Saving edit plans…", force=True)
    summary = f"Tightened {len(clips)} clips, removed {total_removed:.1f}s of pauses and filler words"
    return {"dir": "edit", "clip_count": len(clips), "removed_sec": round(total_removed, 2), "summary": summary}
