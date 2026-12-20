"""FFmpeg command builder and runner for one finished clip.

Video chain:  source -> fps 30 -> aspect crop with face-tracking pan -> punch-in zoom (zoompan)
              -> keep segments trimmed and joined (tight edit) -> caption overlay -> H.264
Audio chain:  speech keeps joined -> loudness normalize -> music (looped, ducked with sidechain) + SFX
              -> AAC
"""

from __future__ import annotations

import math
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ...core.media import MediaError, last_error_line
from ...schemas import OUTPUT_SIZES
from .captions import CaptionComposer

RENDER_FPS = 30


# ---------------------------------------------------------------------------
# Expressions (pure helpers, covered by tests)
# ---------------------------------------------------------------------------


def simplify_points(points: list[tuple[float, float]], min_delta: float = 0.0015, max_gap: float = 1.5) -> list[tuple[float, float]]:
    """Drop points that do not change the value enough, keeping the last point."""
    if len(points) <= 2:
        return list(points)
    out: list[tuple[float, float]] = [points[0]]
    for i in range(1, len(points) - 1):
        t, v = points[i]
        pt, pv = out[-1]
        if abs(v - pv) >= min_delta or (t - pt) >= max_gap:
            out.append((t, v))
    out.append(points[-1])
    return out


def piecewise_linear_expr(points: list[tuple[float, float]], var: str = "t") -> str:
    """Piecewise-linear FFmpeg expression through points [(time, value), ...] (sorted by time)."""
    if not points:
        return "0"
    if len(points) == 1:
        return f"{points[0][1]:.5f}"
    parts_t: list[str] = []
    parts_e: list[str] = []
    for i in range(len(points) - 1):
        t0, v0 = points[i]
        t1, v1 = points[i + 1]
        dt = max(1e-6, t1 - t0)
        slope = (v1 - v0) / dt
        parts_e.append(f"({v0:.5f}+({var}-{t0:.3f})*{slope:.6f})")
        parts_t.append(f"{t1:.3f}")
    expr = f"{points[-1][1]:.5f}"
    for t_bound, part in zip(reversed(parts_t), reversed(parts_e)):
        expr = f"if(lt({var},{t_bound}),{part},{expr})"
    return expr


def build_zoom_points(cues: list[dict[str, float]], duration: float, ramp: float = 0.35) -> list[tuple[float, float]]:
    """Turn zoom cues into a zoom-over-time curve. Outside cues the zoom is 1.0."""
    points: list[tuple[float, float]] = [(0.0, 1.0)]
    for cue in sorted(cues, key=lambda c: c["start"]):
        a = max(0.0, float(cue["start"]))
        b = min(duration, float(cue["end"]))
        z = float(cue.get("zoom", 1.12))
        if b - a < 0.4 or z <= 1.0:
            continue
        r = min(ramp, (b - a) / 3.0)
        points.extend([(a, 1.0), (a + r, z), (b - r, z), (b, 1.0)])
    points.sort(key=lambda p: p[0])
    # Remove conflicting times (keep last) so the curve is a function.
    dedup: list[tuple[float, float]] = []
    for p in points:
        if dedup and abs(p[0] - dedup[-1][0]) < 1e-4:
            dedup[-1] = p
        else:
            dedup.append(p)
    return dedup


@dataclass(frozen=True)
class CropPlan:
    crop_w: int
    crop_h: int
    x_expr: str
    y_expr: str
    axis: str  # "x" | "y" | "none"


def build_crop_plan(
    src_w: int,
    src_h: int,
    out_w: int,
    out_h: int,
    points: list[tuple[float, float, float]],
    duration: float,
) -> CropPlan:
    """Plan the aspect crop and smooth pan. points = [(t, cx, cy)] normalized crop centers."""
    src_aspect = src_w / max(1, src_h)
    dst_aspect = out_w / out_h
    eps = 0.01
    if src_aspect > dst_aspect + eps:
        axis = "x"
        crop_h = src_h
        crop_w = int(round(src_h * dst_aspect)) // 2 * 2
    elif src_aspect < dst_aspect - eps:
        axis = "y"
        crop_w = src_w
        crop_h = int(round(src_w / dst_aspect)) // 2 * 2
    else:
        axis = "none"
        crop_w = src_w // 2 * 2
        crop_h = src_h // 2 * 2
    crop_w = max(2, min(src_w, crop_w))
    crop_h = max(2, min(src_h, crop_h))
    # Normalize points onto the timeline with a leading/trailing anchor.
    pts = sorted((max(0.0, min(duration, float(t))), float(cx), float(cy)) for t, cx, cy in points)
    if not pts:
        pts = [(0.0, 0.5, 0.5)]
    if pts[0][0] > 0.0:
        pts.insert(0, (0.0, pts[0][1], pts[0][2]))
    if pts[-1][0] < duration:
        pts.append((duration, pts[-1][1], pts[-1][2]))

    if axis == "x":
        xmax = max(0, src_w - crop_w)
        if xmax == 0:
            return CropPlan(crop_w, crop_h, "0", "0", "none")
        raw = simplify_points([(t, max(0.0, min(xmax, cx * src_w - crop_w / 2.0))) for t, cx, _ in pts])
        return CropPlan(crop_w, crop_h, piecewise_linear_expr(raw, "t"), "0", axis)
    if axis == "y":
        ymax = max(0, src_h - crop_h)
        if ymax == 0:
            return CropPlan(crop_w, crop_h, "0", "0", "none")
        raw = simplify_points([(t, max(0.0, min(ymax, cy * src_h - crop_h / 2.0))) for t, _, cy in pts])
        return CropPlan(crop_w, crop_h, "0", piecewise_linear_expr(raw, "t"), axis)
    return CropPlan(crop_w, crop_h, "0", "0", "none")


# ---------------------------------------------------------------------------
# Command builder
# ---------------------------------------------------------------------------


@dataclass
class ClipRenderSpec:
    source: Path
    output: Path
    clip_start: float
    clip_duration: float
    keeps: list[list[float]]          # clip-relative seconds
    points: list[tuple[float, float, float]]
    zoom_cues: list[dict[str, float]]
    sfx_times: list[float]            # edited-timeline seconds
    aspect_ratio: str
    style: str
    fps: int = RENDER_FPS
    crf: int = 21
    preset: str = "veryfast"
    music_path: Path | None = None
    music_volume: float = 0.24
    sfx_path: Path | None = None
    source_has_audio: bool = True
    source_size: tuple[int, int] = (0, 0)


def edited_duration(keeps: list[list[float]], fallback: float) -> float:
    total = sum(max(0.0, float(b) - float(a)) for a, b in keeps)
    return total if total > 0.05 else fallback


def build_ffmpeg_command(spec: ClipRenderSpec, composer: CaptionComposer, caption_frames: int) -> tuple[list[str], float, float]:
    """Return (ffmpeg args, edited duration, band height). Caption frames are piped to stdin."""
    out_w, out_h = OUTPUT_SIZES.get(spec.aspect_ratio, OUTPUT_SIZES["9:16"])
    fps = spec.fps
    D = max(0.1, float(spec.clip_duration))
    keeps = [[max(0.0, float(a)), min(D, float(b))] for a, b in (spec.keeps or [[0.0, D]])]
    keeps = [[a, b] for a, b in keeps if b - a > 0.05] or [[0.0, D]]
    ED = edited_duration(keeps, D)
    K = len(keeps)

    # --- Inputs -----------------------------------------------------------
    args: list[str] = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{spec.clip_start:.3f}", "-t", f"{D + 0.25:.3f}", "-i", str(spec.source),
        "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{composer.w}x{composer.h}", "-r", str(fps), "-i", "pipe:0",
    ]
    next_idx = 2
    music_idx: int | None = None
    sfx_idx: int | None = None
    if spec.music_path is not None:
        args += ["-stream_loop", "-1", "-i", str(spec.music_path)]
        music_idx = next_idx
        next_idx += 1
    sfx_times = [t for t in spec.sfx_times if 0.05 < t < ED - 0.15][:4] if spec.sfx_path is not None else []
    if sfx_times:
        args += ["-i", str(spec.sfx_path)]
        sfx_idx = next_idx
        next_idx += 1

    # --- Video graph ------------------------------------------------------
    f: list[str] = []
    src_w, src_h = spec.source_size
    if not src_w or not src_h:
        raise MediaError("Source size is missing for the render.")
    crop = build_crop_plan(src_w, src_h, out_w, out_h, spec.points, D)
    zp_points = build_zoom_points(spec.zoom_cues, D)
    zoom_expr = piecewise_linear_expr(zp_points, f"(on/{fps})") if len(zp_points) > 1 else "1"

    f.append(f"[0:v]fps={fps},trim=duration={D + 0.2:.3f},setpts=PTS-STARTPTS[v0]")
    f.append(f"[v0]crop=w={crop.crop_w}:h={crop.crop_h}:x='{crop.x_expr}':y='{crop.y_expr}'[vcrop]")
    f.append(
        f"[vcrop]zoompan=z='{zoom_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={out_w}x{out_h}:fps={fps}[vz]"
    )
    if K > 1:
        splits = "".join(f"[vs{i}]" for i in range(K))
        f.append(f"[vz]split={K}{splits}")
        labels = ""
        for i, (a, b) in enumerate(keeps):
            f.append(f"[vs{i}]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[tv{i}]")
            labels += f"[tv{i}]"
        f.append(f"{labels}concat=n={K}:v=1:a=0[vcat]")
    else:
        f.append("[vz]null[vcat]")
    band_y = composer.band_y
    band_full_h = composer.band_full_h
    f.append(f"[1:v]scale={out_w}:{band_full_h}:flags=lanczos[cap]")
    # Light colour polish (a small contrast and saturation lift) before the final pixel format.
    f.append(f"[vcat][cap]overlay=x=0:y={band_y}:format=auto,eq=contrast=1.05:saturation=1.08,format=yuv420p[vout]")

    # --- Audio graph ------------------------------------------------------
    audio_ok = spec.source_has_audio
    if audio_ok:
        f.append(f"[0:a]atrim=start=0:end={D + 0.2:.3f},asetpts=PTS-STARTPTS,apad=whole_dur={D + 0.2:.3f},atrim=start=0:end={D + 0.2:.3f},aresample=48000[a0]")
        if K > 1:
            asplits = "".join(f"[as{i}]" for i in range(K))
            f.append(f"[a0]asplit={K}{asplits}")
            alabels = ""
            for i, (a, b) in enumerate(keeps):
                f.append(f"[as{i}]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[av{i}]")
                alabels += f"[av{i}]"
            f.append(f"{alabels}concat=n={K}:v=0:a=1[voice0]")
        else:
            f.append("[a0]anull[voice0]")
        f.append(
            "[voice0]highpass=f=85,acompressor=threshold=-18dB:ratio=2.5:attack=10:release=150,"
            "loudnorm=I=-15:TP=-1.5:LRA=11,aresample=48000[voice]"
        )
        current = "[voice]"
        # SFX mixed with the speech bus.
        if sfx_times and sfx_idx is not None:
            n = len(sfx_times)
            f.append(f"[{sfx_idx}:a]aresample=48000,asplit={n}" + "".join(f"[sfx{i}]" for i in range(n)))
            for i, t in enumerate(sfx_times):
                ms = int(round(t * 1000))
                f.append(f"[sfx{i}]adelay=delays={ms}:all=1,volume=0.55[sfxd{i}]")
            f.append("".join(f"[sfxd{i}]" for i in range(n)) + f"amix=inputs={n}:duration=longest:normalize=0[sfxbus]")
            f.append(f"{current}[sfxbus]amix=inputs=2:duration=first:normalize=0[vsfx]")
            current = "[vsfx]"
        # Music ducked under the speech (sidechain: speech -> music compressor).
        if music_idx is not None:
            fade_st = max(0.0, ED - 1.2)
            f.append(
                f"[{music_idx}:a]aresample=48000,atrim=start=0:end={ED:.3f},asetpts=PTS-STARTPTS,"
                f"volume={spec.music_volume:.3f},afade=t=out:st={fade_st:.3f}:d=1.2[mus]"
            )
            f.append(f"{current}asplit=2[vmain][vsc]")
            f.append("[mus][vsc]sidechaincompress=threshold=0.03:ratio=7:attack=15:release=320:makeup=1[mduck]")
            f.append("[vmain][mduck]amix=inputs=2:duration=first:normalize=0[voice_mus]")
            current = "[voice_mus]"
        f.append(f"{current}alimiter=limit=0.95,afade=t=in:st=0:d=0.04,afade=t=out:st={max(0.0, ED - 0.35):.3f}:d=0.35[aout]")

    graph = ";".join(f)
    args += ["-filter_complex", graph, "-map", "[vout]"]
    if audio_ok:
        args += ["-map", "[aout]"]
    args += [
        "-c:v", "libx264", "-preset", spec.preset, "-crf", str(spec.crf), "-pix_fmt", "yuv420p", "-profile:v", "high",
        "-r", str(fps),
    ]
    if audio_ok:
        args += ["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"]
    args += ["-t", f"{ED:.3f}", "-movflags", "+faststart", str(spec.output)]
    return args, ED, band_full_h


def render_clip(
    spec: ClipRenderSpec,
    composer: CaptionComposer,
    source_size: tuple[int, int],
    *,
    timeout: float = 900.0,
) -> float:
    """Render one clip. Pipes caption frames to FFmpeg. Returns the edited duration."""
    from dataclasses import replace

    spec = replace(spec, source_size=source_size)
    frames = int(math.ceil(edited_duration(spec.keeps, spec.clip_duration) * spec.fps)) + 2
    args, ED, _ = build_ffmpeg_command(spec, composer, frames)
    spec.output.parent.mkdir(parents=True, exist_ok=True)
    import tempfile

    # FFmpeg stderr goes to a temp file so a chatty error can never fill a pipe and deadlock.
    with tempfile.TemporaryFile() as err_file:
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err_file)
        assert proc.stdin is not None
        try:
            for i in range(frames):
                proc.stdin.write(composer.frame(i / spec.fps))
            proc.stdin.close()
            rc = proc.wait(timeout=timeout)
        except BrokenPipeError:
            try:
                proc.stdin.close()
            except OSError:
                pass
            rc = proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            raise MediaError("Rendering this clip took too long and was stopped.")
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        err_file.seek(0)
        stderr = err_file.read().decode("utf-8", errors="replace")
    if rc != 0:
        detail = last_error_line(stderr, "FFmpeg failed")
        raise MediaError(f"FFmpeg could not render the clip: {detail}")
    if not spec.output.exists() or spec.output.stat().st_size < 1000:
        raise MediaError("FFmpeg finished but the clip file is missing.")
    return ED


def make_thumbnail(clip_path: Path, thumb_path: Path, duration: float) -> None:
    at = max(0.0, min(1.0, duration * 0.25))
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", f"{at:.2f}", "-i", str(clip_path), "-frames:v", "1", "-vf", "scale=360:-2", "-q:v", "3", str(thumb_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not thumb_path.exists():
        raise MediaError(f"Thumbnail failed: {last_error_line(proc.stderr)}")
