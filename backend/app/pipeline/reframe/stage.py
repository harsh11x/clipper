"""Reframe stage: work out where the subject is, so the vertical crop can follow the face.

For every clip we sample frames from the source, find the largest face with OpenCV's
Haar cascade, and store a smooth pan path (normalized 0..1 center of the crop window).
If no face is found, or OpenCV is not available, the path falls back to a fixed center.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path
from typing import Any

from sqlalchemy import select

from ...models import Clip
from ...pipeline.base import PermanentError, StageContext
from ..ingest.upload import UploadProvider
from ..registry import register_stage

log = logging.getLogger(__name__)

_CASCADE_PATH = Path(__file__).resolve().parents[2] / "assets" / "haarcascade_frontalface_default.xml"
_CASCADE: Any = None
_CASCADE_TRIED = False


def _get_cascade():
    global _CASCADE, _CASCADE_TRIED
    if _CASCADE_TRIED:
        return _CASCADE
    _CASCADE_TRIED = True
    try:
        import cv2

        if not _CASCADE_PATH.exists():
            log.warning("Face cascade file is missing: %s", _CASCADE_PATH)
            return None
        cascade = cv2.CascadeClassifier(str(_CASCADE_PATH))
        if cascade.empty():
            log.warning("Face cascade could not be loaded.")
            return None
        _CASCADE = cascade
    except Exception as exc:
        log.warning("OpenCV is not available for face tracking: %s", exc)
        _CASCADE = None
    return _CASCADE


def _smooth(values: list[float], radius: int = 2) -> list[float]:
    out: list[float] = []
    n = len(values)
    for i in range(n):
        lo = max(0, i - radius)
        hi = min(n, i + radius + 1)
        out.append(sum(values[lo:hi]) / (hi - lo))
    return out


def track_subject(source: Path, start: float, end: float, *, max_samples: int = 36) -> dict[str, Any]:
    """Sample the clip and return {"points": [[t, cx, cy], ...], "face_ratio": float}.

    Times are relative to the clip start. cx/cy are the normalized crop center (0..1).
    """
    dur = max(0.1, end - start)
    step = max(0.4, dur / max_samples)
    sample_times = [round(i * step, 2) for i in range(int(math.ceil(dur / step)))]
    points: list[list[float]] = []
    face_hits = 0
    cascade = _get_cascade()

    if cascade is None:
        return {"points": [[t, 0.5, 0.5] for t in sample_times], "face_ratio": 0.0}

    try:
        import cv2

        cap = cv2.VideoCapture(str(source))
        if not cap.isOpened():
            return {"points": [[t, 0.5, 0.5] for t in sample_times], "face_ratio": 0.0}
        raw_cx: list[float | None] = []
        raw_cy: list[float | None] = []
        try:
            for t in sample_times:
                cap.set(cv2.CAP_PROP_POS_MSEC, (start + t) * 1000.0)
                ok, frame = cap.read()
                if not ok or frame is None:
                    raw_cx.append(None)
                    raw_cy.append(None)
                    continue
                h, w = frame.shape[:2]
                scale = 480.0 / max(1, w)
                small = cv2.resize(frame, (int(w * scale), int(h * scale))) if scale < 1 else frame
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(28, 28))
                if len(faces) == 0:
                    raw_cx.append(None)
                    raw_cy.append(None)
                    continue
                # Largest face wins; tie-break toward the horizontal center.
                fx, fy, fw, fh = max(faces, key=lambda f: f[2] * f[3])
                sh, sw = gray.shape[:2]
                raw_cx.append((fx + fw / 2.0) / sw)
                raw_cy.append((fy + fh * 0.45) / sh)
                face_hits += 1
        finally:
            cap.release()
    except Exception as exc:
        log.warning("Face tracking failed, using center crop: %s", exc)
        return {"points": [[t, 0.5, 0.5] for t in sample_times], "face_ratio": 0.0}

    n = len(sample_times)
    face_ratio = face_hits / max(1, n)
    cx = [v for v in raw_cx if v is not None]
    cy = [v for v in raw_cy if v is not None]
    default_x = sum(cx) / len(cx) if cx else 0.5
    default_y = sum(cy) / len(cy) if cy else 0.5
    # Fill gaps with the clip median, then smooth. If faces are rare, pull strongly to the center.
    fill_x = [v if v is not None else default_x for v in raw_cx]
    fill_y = [v if v is not None else default_y for v in raw_cy]
    sx = _smooth(fill_x, 2)
    sy = _smooth(fill_y, 2)
    if face_ratio < 0.15:
        sx = [0.5 for _ in sx]
        sy = [0.5 for _ in sy]
    else:
        blend = min(1.0, face_ratio / 0.5)
        sx = [0.5 + (v - 0.5) * blend for v in sx]
        sy = [0.5 + (v - 0.5) * blend for v in sy]
    for t, x, y in zip(sample_times, sx, sy):
        points.append([t, round(min(1.0, max(0.0, x)), 4), round(min(1.0, max(0.0, y)), 4)])
    return {"points": points, "face_ratio": round(face_ratio, 3)}


@register_stage("reframe")
def reframe_stage(ctx: StageContext) -> dict:
    source = ctx.job_dir / "source.mp4"
    if not source.exists():
        found = UploadProvider.find_source(ctx.job_dir)
        if found is None:
            raise PermanentError("The source video is missing. Re-run the download stage.")
        source = found
    clips = list(ctx.db.scalars(select(Clip).where(Clip.job_id == ctx.job_id).order_by(Clip.index)))
    if not clips:
        raise PermanentError("No clips were found. Re-run the highlights stage.")
    aspect = str((ctx.job.options or {}).get("aspect_ratio", "9:16"))
    out_dir = ctx.job_dir / "reframe"
    out_dir.mkdir(parents=True, exist_ok=True)

    tracked = 0
    for i, clip in enumerate(clips):
        ctx.progress(0.05 + 0.9 * (i / len(clips)), f"Tracking the subject in clip {i + 1} of {len(clips)}…")
        plan = track_subject(source, clip.start_sec, clip.end_sec)
        if plan["face_ratio"] >= 0.15:
            tracked += 1
        payload = {
            "clip_id": clip.id,
            "aspect_ratio": aspect,
            "points": plan["points"],
            "face_ratio": plan["face_ratio"],
            "source_duration": clip.duration_sec,
        }
        (out_dir / f"{clip.id}.json").write_text(json.dumps(payload), encoding="utf-8")

    ctx.progress(0.98, "Saving crop plans…", force=True)
    summary = f"Tracked faces in {tracked} of {len(clips)} clips" + ("" if tracked else " (using center crop)")
    return {"dir": "reframe", "clip_count": len(clips), "tracked": tracked, "summary": summary}
