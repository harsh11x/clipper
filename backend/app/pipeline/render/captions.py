"""Word-by-word animated captions rendered with Pillow.

The composer builds a transparent RGBA overlay (half resolution) and streams raw frames to
FFmpeg, which overlays it on the clip. This needs no libass build of FFmpeg and gives full
control over the 8 caption presets.
"""

from __future__ import annotations

import functools
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFilter, ImageFont

CAPTION_STYLES = ("hormozi", "pop", "neon", "minimal", "karaoke", "boxed", "outline", "gradient")


@dataclass(frozen=True)
class Style:
    font_kind: str = "heavy"          # heavy | bold | regular
    upper: bool = True
    size: float = 0.070               # fraction of the short side of the output
    base_color: tuple[int, int, int] = (255, 255, 255)
    active_color: tuple[int, int, int] = (255, 230, 0)
    past_color: tuple[int, int, int] | None = None
    upcoming_alpha: int = 255
    stroke_color: tuple[int, int, int] | None = (0, 0, 0)
    stroke: float = 0.08              # fraction of the font size
    shadow: bool = True
    box: bool = False
    pill: bool = False
    glow: tuple[int, int, int] | None = None
    gradient: bool = False
    max_words: int = 3
    max_chunk_sec: float = 2.8
    anim: str = "pop"                 # pop | none
    pop_scale: float = 1.10
    line_gap: float = 1.16


STYLES: dict[str, Style] = {
    "hormozi": Style(size=0.070, font_kind="heavy", active_color=(255, 230, 0), stroke=0.085, anim="pop", pop_scale=1.10, max_words=3),
    "pop": Style(size=0.066, font_kind="heavy", active_color=(255, 196, 0), stroke=0.085, anim="pop", pop_scale=1.22, max_words=3),
    "neon": Style(size=0.066, font_kind="heavy", base_color=(120, 245, 255), active_color=(255, 255, 255), glow=(0, 220, 255), stroke_color=(8, 18, 60), stroke=0.045, anim="pop", pop_scale=1.06, max_words=3, shadow=False),
    "minimal": Style(size=0.050, font_kind="bold", upper=False, base_color=(255, 255, 255), active_color=(255, 224, 130), stroke_color=None, stroke=0.0, shadow=False, pill=True, anim="none", max_words=5, max_chunk_sec=3.4),
    "karaoke": Style(size=0.066, font_kind="heavy", base_color=(255, 255, 255), active_color=(90, 255, 150), past_color=(255, 255, 255), upcoming_alpha=165, stroke=0.085, anim="none", max_words=4),
    "boxed": Style(size=0.058, font_kind="heavy", base_color=(255, 255, 255), active_color=(10, 10, 10), stroke_color=None, stroke=0.0, shadow=False, box=True, anim="none", max_words=3),
    "outline": Style(size=0.080, font_kind="heavy", base_color=(255, 255, 255), active_color=(255, 255, 255), stroke=0.115, anim="pop", pop_scale=1.14, max_words=2),
    "gradient": Style(size=0.070, font_kind="heavy", base_color=(255, 255, 255), active_color=(255, 255, 255), stroke=0.085, gradient=True, anim="pop", pop_scale=1.08, max_words=3),
}

BAND_FRACTION = 0.28  # caption band height as a fraction of the output height (max 2 lines)


@dataclass
class CaptionWord:
    start: float
    end: float
    text: str


@dataclass
class CaptionChunk:
    start: float
    end: float
    words: list[CaptionWord] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------


def _fc_match(name: str) -> tuple[str, str] | None:
    if not shutil.which("fc-match"):
        return None
    try:
        out = subprocess.run(["fc-match", "-f", "%{family}|%{file}", name], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if "|" not in out:
        return None
    family, path = out.split("|", 1)
    return family.strip(), path.strip()


_FALLBACK_FONTS = {
    "heavy": [
        "/System/Library/Fonts/Supplemental/Arial Black.ttf",
        "/System/Library/Fonts/Supplemental/Impact.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
    "bold": [
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ],
    "regular": [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ],
}

_FC_NAMES = {
    "heavy": ["Arial Black", "Impact", "DejaVu Sans:bold", "Liberation Sans:bold"],
    "bold": ["Arial:bold", "Helvetica:bold", "DejaVu Sans:bold", "Liberation Sans:bold"],
    "regular": ["Arial", "Helvetica", "DejaVu Sans", "Liberation Sans"],
}


@functools.lru_cache(maxsize=8)
def find_font_path(kind: str) -> str | None:
    """Find a font file for a weight. Works on macOS and on Linux/Docker (fontconfig or DejaVu)."""
    for name in _FC_NAMES.get(kind, _FC_NAMES["bold"]):
        match = _fc_match(name)
        if match is None:
            break
        family, path = match
        wanted = name.split(":")[0].lower()
        if wanted.split()[0] in family.lower() and Path(path).exists():
            return path
    for path in _FALLBACK_FONTS.get(kind, _FALLBACK_FONTS["bold"]):
        if Path(path).exists():
            return path
    # Last resort: let Pillow try its built-in font.
    return None


@functools.lru_cache(maxsize=64)
def load_font(kind: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = find_font_path(kind)
    if path:
        try:
            return ImageFont.truetype(path, max(8, int(size)))
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=max(8, int(size)))  # type: ignore[call-arg]
    except TypeError:
        return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Words and chunks
# ---------------------------------------------------------------------------


def map_words_to_edited_timeline(
    segments: list[dict[str, Any]],
    clip_start: float,
    clip_end: float,
    keeps: list[list[float]],
) -> list[CaptionWord]:
    """Take transcript words inside the clip and move them to the edited (post-cut) timeline.

    keeps are clip-relative [start, end] segments in the original clip timeline.
    Words that fall in removed parts are dropped or clamped to the keep segment.
    """
    if not keeps:
        keeps = [[0.0, max(0.01, clip_end - clip_start)]]
    # Precompute edited offset for each keep segment.
    offsets: list[tuple[float, float, float]] = []  # (seg_start, seg_end, edited_start)
    cursor = 0.0
    for a, b in keeps:
        offsets.append((float(a), float(b), cursor))
        cursor += max(0.0, float(b) - float(a))

    out: list[CaptionWord] = []
    for seg in segments:
        for w in seg.get("words") or []:
            ws = float(w["start"]) - clip_start
            we = float(w["end"]) - clip_start
            text = str(w.get("word") or "").strip()
            if not text:
                continue
            mid = (ws + we) / 2.0
            if mid < 0 or mid > clip_end - clip_start:
                continue
            for a, b, edited_start in offsets:
                if a - 0.02 <= mid <= b + 0.02:
                    s = min(max(ws, a), b)
                    e = min(max(we, a), b)
                    if e - s < 0.03:
                        e = min(b, s + 0.08)
                    out.append(CaptionWord(round(edited_start + (s - a), 3), round(edited_start + (e - a), 3), text))
                    break
    out.sort(key=lambda w: w.start)
    # Fix overlaps / zero lengths caused by cuts.
    fixed: list[CaptionWord] = []
    for w in out:
        if fixed and w.start < fixed[-1].end:
            w.start = fixed[-1].end
        if w.end <= w.start:
            w.end = w.start + 0.06
        fixed.append(w)
    return fixed


def display_text(word: str, style: Style) -> str:
    text = word.strip()
    return text.upper() if style.upper else text


def build_chunks(words: list[CaptionWord], style: Style, max_width: float, font: Any) -> list[CaptionChunk]:
    """Group words into short on-screen chunks that fit the caption band width."""
    chunks: list[CaptionChunk] = []
    cur: list[CaptionWord] = []
    cur_w = 0.0
    space_w = font.getlength(" ")

    def flush() -> None:
        nonlocal cur, cur_w
        if cur:
            chunks.append(CaptionChunk(start=cur[0].start, end=cur[-1].end, words=cur))
            cur = []
            cur_w = 0.0

    for w in words:
        ww = font.getlength(display_text(w.text, style))
        add = ww + (space_w if cur else 0.0)
        too_long = cur and (w.start - cur[0].start) > style.max_chunk_sec
        if cur and (len(cur) >= style.max_words or cur_w + add > max_width or too_long):
            flush()
            add = ww
        cur.append(w)
        cur_w += add
    flush()

    # Timing: show until shortly after the last word, without overlapping the next chunk.
    for i, chunk in enumerate(chunks):
        desired_end = chunk.words[-1].end + 0.22
        if i + 1 < len(chunks):
            next_start = chunks[i + 1].start
            chunk.end = max(chunk.start + 0.08, min(desired_end, next_start - 0.02))
        else:
            chunk.end = max(chunk.start + 0.12, desired_end)
    return chunks


# ---------------------------------------------------------------------------
# Frame composer
# ---------------------------------------------------------------------------


class CaptionComposer:
    """Draws the caption overlay frame by frame as raw RGBA (render scale, e.g. half size)."""

    def __init__(
        self,
        words: list[CaptionWord],
        style_name: str,
        out_w: int,
        out_h: int,
        fps: int = 30,
        *,
        render_scale: float = 0.5,
    ):
        self.style_name = style_name if style_name in STYLES else "hormozi"
        self.style = STYLES[self.style_name]
        self.out_w = out_w
        self.out_h = out_h
        self.fps = fps
        self.scale = render_scale
        self.band_full_h = int(out_h * BAND_FRACTION) // 2 * 2
        self.band_y = int(round(out_h * 0.66 - self.band_full_h / 2))
        self.band_y = max(0, min(out_h - self.band_full_h, self.band_y))
        self.w = max(2, int(round(out_w * render_scale)) // 2 * 2)
        self.h = max(2, int(round(self.band_full_h * render_scale)) // 2 * 2)

        base_dim = min(out_w, out_h) * (1.35 if out_w > out_h else 1.0)
        self.font_size = max(18.0, self.style.size * base_dim * render_scale)
        self.font = load_font(self.style.font_kind, int(round(self.font_size)))
        self.max_width = self.w * 0.88
        self.chunks = build_chunks(words, self.style, self.max_width, self.font) if words else []
        self._transparent = bytes(self.w * self.h * 4)
        self._cache: dict[tuple, bytes] = {}
        self._cache_chunk: int = -1
        self._gradient = self._make_gradient()

    def _make_gradient(self) -> Image.Image:
        h = 64
        img = Image.new("RGB", (4, h))
        px = img.load()
        top = (255, 92, 122)
        bottom = (255, 205, 60)
        for y in range(h):
            t = y / max(1, h - 1)
            color = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
            for x in range(4):
                px[x, y] = color  # type: ignore[index]
        return img

    # -- layout -----------------------------------------------------------

    def _layout_chunk(self, chunk: CaptionChunk, font: Any, scale: float = 1.0, font_size: float | None = None) -> list[list[tuple[int, str, float, float]]]:
        """Split a chunk into lines. Returns lines of (word_index, text, x, width) at the given scale."""
        style = self.style
        size = font_size if font_size is not None else self.font_size
        space_w = font.getlength(" ")
        lines: list[list[tuple[int, str, float, float]]] = []
        cur_line: list[tuple[int, str, float, float]] = []
        cur_w = 0.0
        max_w = self.max_width / scale
        for idx, w in enumerate(chunk.words):
            text = display_text(w.text, style)
            ww = font.getlength(text)
            add = ww + (space_w if cur_line else 0.0)
            if cur_line and cur_w + add > max_w:
                lines.append(cur_line)
                cur_line = []
                cur_w = 0.0
                add = ww
            x = cur_w + (space_w if cur_line else 0.0)
            cur_line.append((idx, text, x, ww))
            cur_w = x + ww
        if cur_line:
            lines.append(cur_line)
        return lines

    def _draw_state(self, chunk: CaptionChunk, active: int, pop: float) -> bytes:
        style = self.style
        img = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        font = self.font
        size = self.font_size
        stroke_w = int(round(size * style.stroke)) if style.stroke_color and style.stroke > 0 else 0
        stroke_fill = (*style.stroke_color, 255) if style.stroke_color else None

        # If the active word is popping, lay out with the base font, then draw that word bigger.
        pop_scale = pop if (style.anim == "pop" and active >= 0) else 1.0
        lines = self._layout_chunk(chunk, font)
        line_h = size * style.line_gap
        block_h = line_h * len(lines)
        center_y = self.h / 2.0
        first_baseline = center_y - block_h / 2.0 + size * 0.98

        # Optional background pill behind all lines (minimal style).
        if style.pill and lines:
            pad_x, pad_y = size * 0.45, size * 0.32
            widths = [max(w[2] + w[3] for w in line) for line in lines]
            pill_w = min(self.w - 2, max(widths) + pad_x * 2)
            pill_h = block_h + pad_y * 2 - (line_h - size) * 0.8
            x0 = (self.w - pill_w) / 2.0
            y0 = center_y - pill_h / 2.0
            draw.rounded_rectangle([x0, y0, x0 + pill_w, y0 + pill_h], radius=size * 0.42, fill=(0, 0, 0, 150))

        for line_idx, line in enumerate(lines):
            line_w = max(w[2] + w[3] for w in line)
            start_x = (self.w - line_w) / 2.0
            baseline = first_baseline + line_idx * line_h
            for w_idx, text, wx, ww in line:
                x = start_x + wx
                is_active = w_idx == active
                is_past = active >= 0 and w_idx < active

                if style.box:
                    self._draw_box_word(draw, x, baseline, text, ww, size, is_active)
                    continue

                scale = pop_scale if is_active else 1.0
                color = style.active_color if is_active else style.base_color
                alpha = 255
                if style.past_color is not None and is_past:
                    color = style.past_color
                elif not is_active and style.upcoming_alpha < 255 and active >= 0 and style.past_color is None:
                    alpha = style.upcoming_alpha
                elif not is_active and style.past_color is not None and not is_past:
                    alpha = style.upcoming_alpha

                if scale != 1.0:
                    big_font = load_font(style.font_kind, int(round(size * scale)))
                    big_w = big_font.getlength(text)
                    bx = x - (big_w - ww) / 2.0
                    self._draw_word(img, draw, big_font, text, bx, baseline, color, alpha, stroke_w, stroke_fill, is_active=True)
                else:
                    self._draw_word(img, draw, font, text, x, baseline, color, alpha, stroke_w, stroke_fill, is_active=False)

        if style.glow is not None and lines:
            img = self._apply_glow(img)
        return img.tobytes()

    def _draw_word(
        self,
        img: Image.Image,
        draw: ImageDraw.ImageDraw,
        font: Any,
        text: str,
        x: float,
        baseline: float,
        color: tuple[int, int, int],
        alpha: int,
        stroke_w: int,
        stroke_fill: tuple[int, int, int, int] | None,
        *,
        is_active: bool,
    ) -> None:
        style = self.style
        size = self.font_size
        if style.gradient and is_active:
            # 1) black stroke + shadow, 2) gradient filled glyphs via a mask.
            if stroke_w:
                draw.text((x, baseline), text, font=font, fill=(0, 0, 0, 255), anchor="ls", stroke_width=stroke_w, stroke_fill=(0, 0, 0, 255))
            wpx = int(font.getlength(text)) + 4
            hpx = int(size * 1.25) + 4
            mask = Image.new("L", (max(1, wpx), max(1, hpx)), 0)
            ImageDraw.Draw(mask).text((2, hpx - size * 0.25 - 2), text, font=font, fill=255, anchor="ls")
            grad = self._gradient.resize((max(1, wpx), max(1, hpx)))
            img.paste(grad, (int(round(x)) - 2, int(round(baseline)) - hpx + int(size * 0.25) + 2), mask)
            return
        if style.shadow:
            off = size * 0.055
            draw.text((x + off, baseline + off), text, font=font, fill=(0, 0, 0, 150), anchor="ls", stroke_width=stroke_w, stroke_fill=(0, 0, 0, 140))
        draw.text(
            (x, baseline), text, font=font, fill=(*color, alpha), anchor="ls",
            stroke_width=stroke_w, stroke_fill=stroke_fill,
        )

    def _draw_box_word(self, draw: ImageDraw.ImageDraw, x: float, baseline: float, text: str, ww: float, size: float, is_active: bool) -> None:
        font = self.font
        pad_x = size * 0.22
        pad_y = size * 0.18
        h = size * 1.18
        top = baseline - size * 0.98 - pad_y * 0.3
        box = [x - pad_x, top, x + ww + pad_x, top + h]
        radius = size * 0.18
        if is_active:
            draw.rounded_rectangle(box, radius=radius, fill=(255, 255, 255, 255))
            draw.text((x + ww / 2.0, top + h / 2.0 - size * 0.04), text, font=font, fill=(10, 10, 10, 255), anchor="mm")
        else:
            draw.rounded_rectangle(box, radius=radius, fill=(0, 0, 0, 200), outline=(255, 255, 255, 230), width=max(2, int(size * 0.045)))
            draw.text((x + ww / 2.0, top + h / 2.0 - size * 0.04), text, font=font, fill=(255, 255, 255, 255), anchor="mm")

    def _apply_glow(self, img: Image.Image) -> Image.Image:
        glow_color = self.style.glow
        assert glow_color is not None
        # Blur the alpha channel to make a halo behind the crisp text.
        alpha = img.getchannel("A")
        blurred_alpha = alpha.filter(ImageFilter.GaussianBlur(radius=self.font_size * 0.14))
        blurred_alpha = blurred_alpha.point(lambda v: min(255, int(v * 1.6)))
        glow_layer = Image.new("RGBA", img.size, (*glow_color, 0))
        glow_layer.putalpha(blurred_alpha)
        out = Image.new("RGBA", img.size, (0, 0, 0, 0))
        out.alpha_composite(glow_layer)
        out.alpha_composite(glow_layer)  # stronger halo
        out.alpha_composite(img)
        return out

    # -- public API -------------------------------------------------------

    def frame_count(self, duration: float) -> int:
        return max(1, int(round(duration * self.fps)))

    def frame(self, t: float) -> bytes:
        """Return RGBA bytes for the overlay at edited time t (seconds)."""
        chunk_idx = -1
        for i, c in enumerate(self.chunks):
            if c.start <= t < c.end:
                chunk_idx = i
                break
            if t < c.start:
                break
        if chunk_idx < 0:
            return self._transparent
        chunk = self.chunks[chunk_idx]
        active = -1
        for wi, w in enumerate(chunk.words):
            if w.start <= t + 0.001:
                active = wi
            else:
                break
        pop = 1.0
        if self.style.anim == "pop" and active >= 0:
            elapsed = t - chunk.words[active].start
            if 0 <= elapsed < 2.0 / self.fps:
                pop = self.style.pop_scale
            elif 2.0 / self.fps <= elapsed < 4.0 / self.fps:
                pop = 1.0 + (self.style.pop_scale - 1.0) * 0.45
        key = (chunk_idx, active, round(pop, 3))
        if chunk_idx != self._cache_chunk:
            self._cache.clear()
            self._cache_chunk = chunk_idx
        data = self._cache.get(key)
        if data is None:
            data = self._draw_state(chunk, active, pop)
            if len(self._cache) < 24:
                self._cache[key] = data
        return data

    def iter_frames(self, duration: float) -> Iterable[bytes]:
        for i in range(self.frame_count(duration)):
            yield self.frame(i / self.fps)


def words_in_range(words: list[CaptionWord], start: float, end: float) -> int:
    return sum(1 for w in words if start <= (w.start + w.end) / 2 <= end)
