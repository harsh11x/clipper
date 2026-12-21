"""Music library: track selection, plus generated demo tracks so the default flow has music.

Tracks only ever come from the user's library (data/music and the music_tracks table).
The demo tracks are made locally with numpy (no downloads, no scraping) and can be deleted
from the Library page.
"""

from __future__ import annotations

import logging
import wave
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...config import Settings
from ...core import storage
from ...models import MusicTrack
from ...schemas import MUSIC_MOODS

log = logging.getLogger(__name__)

SR = 44100


# ---------------------------------------------------------------------------
# Demo track synthesis
# ---------------------------------------------------------------------------


def _note(freq: float, dur: float, amp: float = 0.3, wave_type: str = "sine", attack: float = 0.01, decay: float = 0.25) -> np.ndarray:
    t = np.arange(int(dur * SR), dtype=np.float32) / SR
    phase = 2 * np.pi * freq * t
    if wave_type == "sine":
        sig = np.sin(phase)
    elif wave_type == "tri":
        sig = 2 / np.pi * np.arcsin(np.sin(phase))
    elif wave_type == "saw":
        sig = 2 * ((freq * t) % 1.0) - 1.0
    else:  # soft square
        sig = np.tanh(2.5 * np.sin(phase))
    env = np.minimum(1.0, t / max(attack, 1e-4)) * np.exp(-t / max(decay, 1e-4))
    return (amp * env * sig).astype(np.float32)


def _freq(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


def _synth_track(
    *,
    bpm: float,
    duration: float,
    progression: list[list[int]],
    drums: str,
    seed: int,
    brightness: float = 1.0,
    pad_level: float = 0.22,
) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(duration * SR)
    mix = np.zeros((n, 2), dtype=np.float32)
    beat = 60.0 / bpm
    bar = beat * 4
    chord_len = bar * 2

    def add(buf: np.ndarray, at: float, gain: float = 1.0, pan: float = 0.0) -> None:
        start = int(at * SR)
        if start >= n or start < 0:
            return
        end = min(n, start + len(buf))
        seg = buf[: end - start] * gain
        left = np.sqrt(0.5 * (1.0 - pan)) * 1.414
        right = np.sqrt(0.5 * (1.0 + pan)) * 1.414
        mix[start:end, 0] += seg * left
        mix[start:end, 1] += seg * right

    # Pads, bass and arpeggios
    t_bar = 0.0
    chord_idx = 0
    while t_bar < duration:
        chord = progression[chord_idx % len(progression)]
        # Pad: two detuned triangles per chord note, slow attack
        pad_dur = chord_len + 0.4
        for k, midi in enumerate(chord):
            for detune in (-0.06, 0.06):
                buf = _note(_freq(midi + detune), pad_dur, amp=pad_level, wave_type="tri", attack=0.6, decay=pad_dur * 0.9)
                pan = (-0.4, 0.4)[k % 2]
                add(buf, t_bar, 1.0, pan)
        # Bass: root on beats 1 and 3 (or every beat for energetic)
        root = chord[0] - 24
        bass_beats = [0, 2] if drums != "four" else [0, 1, 2, 3]
        for b in bass_beats:
            add(_note(_freq(root), beat * 0.95, amp=0.34, wave_type="sine", attack=0.005, decay=0.35), t_bar + b * beat)
        # Arpeggio: 8th notes on chord tones
        steps = int(chord_len / (beat / 2))
        for s in range(steps):
            midi = chord[(s * 2 + chord_idx) % len(chord)] + 12
            amp = 0.07 * brightness * (1.0 if s % 2 == 0 else 0.7)
            add(
                _note(_freq(midi), beat * 0.48, amp=amp, wave_type="sine", attack=0.004, decay=0.11),
                t_bar + s * (beat / 2),
                pan=float(rng.uniform(-0.35, 0.35)),
            )
        t_bar += chord_len
        chord_idx += 1

    # Drums
    tt = 0.0
    beat_n = 0
    while tt < duration:
        pos = beat_n % 4
        if drums == "four":
            add(_note(110, 0.22, amp=0.5, wave_type="sine", attack=0.002, decay=0.055), tt)
            add(_note(50, 0.25, amp=0.35, wave_type="sine", attack=0.002, decay=0.08), tt)
            if pos in (1, 3):
                clap = rng.normal(0, 1, int(0.12 * SR)).astype(np.float32)
                clap *= np.exp(-np.arange(len(clap)) / (0.03 * SR))
                add(clap * 0.12, tt)
            hat = rng.normal(0, 1, int(0.04 * SR)).astype(np.float32)
            hat = np.diff(hat, prepend=0) * np.exp(-np.arange(len(hat)) / (0.012 * SR))
            add(hat * 0.08, tt + beat / 2)
        elif drums == "soft":
            if pos == 0:
                add(_note(70, 0.25, amp=0.38, wave_type="sine", attack=0.002, decay=0.08), tt)
            if pos == 2:
                clap = rng.normal(0, 1, int(0.1 * SR)).astype(np.float32) * np.exp(-np.arange(int(0.1 * SR)) / (0.025 * SR))
                add(clap * 0.06, tt)
            hat = rng.normal(0, 1, int(0.035 * SR)).astype(np.float32) * np.exp(-np.arange(int(0.035 * SR)) / (0.01 * SR))
            add(hat * 0.045, tt + beat / 2)
        elif drums == "cinematic":
            if pos == 0:
                hit = _note(48, 0.7, amp=0.42, wave_type="sine", attack=0.003, decay=0.22)
                add(hit, tt)
        tt += beat
        beat_n += 1

    # Gentle master: fade in/out and soft clip
    fade = int(0.05 * SR)
    mix[:fade] *= np.linspace(0, 1, fade, dtype=np.float32)[:, None]
    tail = int(0.8 * SR)
    mix[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)[:, None]
    peak = float(np.max(np.abs(mix))) or 1.0
    mix = np.tanh(mix / peak * 1.25) * 0.86
    return mix.astype(np.float32)


def _write_wav(path: Path, stereo: np.ndarray) -> None:
    pcm = np.clip(stereo, -1.0, 1.0)
    data = (pcm * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(data.tobytes())


DEMO_TRACKS: list[dict[str, Any]] = [
    {
        "title": "Golden Hour", "artist": "ClipForge demo", "mood": "chill", "energy": 2, "bpm": 92, "seed": 11,
        "progression": [[60, 64, 67], [57, 60, 64], [53, 57, 60], [55, 59, 62]],  # C  Am  F  G
        "drums": "soft", "pad_level": 0.24, "brightness": 0.8,
    },
    {
        "title": "Momentum", "artist": "ClipForge demo", "mood": "energetic", "energy": 4, "bpm": 124, "seed": 23,
        "progression": [[62, 66, 69], [69, 73, 76], [66, 69, 73], [64, 67, 71]],  # D  A  F#m  E
        "drums": "four", "pad_level": 0.18, "brightness": 1.1,
    },
    {
        "title": "Cinematic Rise", "artist": "ClipForge demo", "mood": "dramatic", "energy": 3, "bpm": 100, "seed": 37,
        "progression": [[57, 60, 64], [53, 57, 60], [60, 64, 67], [55, 59, 62]],  # Am F C G
        "drums": "cinematic", "pad_level": 0.28, "brightness": 0.9,
    },
    {
        "title": "Feel Good Bounce", "artist": "ClipForge demo", "mood": "funny", "energy": 3, "bpm": 112, "seed": 41,
        "progression": [[67, 71, 74], [64, 67, 71], [60, 64, 67], [62, 65, 69]],  # G  Em  C  D
        "drums": "soft", "pad_level": 0.16, "brightness": 1.3,
    },
    {
        "title": "Bright Horizon", "artist": "ClipForge demo", "mood": "inspiring", "energy": 3, "bpm": 104, "seed": 53,
        "progression": [[65, 69, 72], [60, 64, 67], [62, 65, 69], [67, 71, 74]],  # F  C  Dm  G
        "drums": "soft", "pad_level": 0.26, "brightness": 1.0,
    },
]


def _ensure_demo_file(settings: Settings, spec: dict[str, Any], wav_path: Path, remote: bool) -> int:
    """Make sure one demo track exists (local file and, when remote, in Blob). Returns its size."""
    if remote:
        info = storage.music_head(wav_path.name)
        if info is not None:
            # Already in Blob: no need to generate it again (the worker downloads it in render).
            if not wav_path.exists():
                return int(info.get("size") or 0)
            return wav_path.stat().st_size
    if not wav_path.exists():
        log.info("Generating demo music track %s", spec["title"])
        stereo = _synth_track(
            bpm=spec["bpm"], duration=36.0, progression=spec["progression"], drums=spec["drums"],
            seed=spec["seed"], brightness=spec["brightness"], pad_level=spec["pad_level"],
        )
        _write_wav(wav_path, stereo)
    size = wav_path.stat().st_size
    if remote:
        storage.upload_music_file(wav_path, wav_path.name)
    return size


def generate_demo_tracks(settings: Settings) -> list[MusicTrack]:
    """Create the demo tracks on disk (about 36 s each, looped by the renderer)."""
    settings.music_dir.mkdir(parents=True, exist_ok=True)
    remote = storage.remote_enabled(settings)
    out: list[MusicTrack] = []
    for spec in DEMO_TRACKS:
        track_id = f"demo{spec['mood'][:4]}"
        wav_path = settings.music_dir / f"{track_id}.wav"
        size = _ensure_demo_file(settings, spec, wav_path, remote)
        out.append(
            MusicTrack(
                id=track_id, title=spec["title"], artist=spec["artist"], mood=spec["mood"], energy=spec["energy"],
                bpm=spec["bpm"], duration_sec=36.0, filename=wav_path.name, size_bytes=size,
            )
        )
    return out


def ensure_demo_music(db: Session, settings: Settings) -> int:
    """If the music library is empty and demo music is on, add the generated demo tracks."""
    if not settings.demo_music:
        return 0
    existing = db.scalar(select(MusicTrack).limit(1))
    if existing is not None:
        return 0
    try:
        tracks = generate_demo_tracks(settings)
    except storage.StorageError as exc:
        log.warning("Could not prepare the demo music tracks: %s", exc)
        return 0
    db.add_all(tracks)
    db.commit()
    log.info("Music library was empty: added %s demo tracks", len(tracks))
    return len(tracks)


def localize_tracks(settings: Settings, tracks: list[MusicTrack]) -> None:
    """On Vercel, download library tracks that are not on this machine yet."""
    storage.localize_music(settings, [t.filename for t in tracks if t.filename])


# ---------------------------------------------------------------------------
# Selection
# ---------------------------------------------------------------------------


def choose_track(tracks: list[MusicTrack], mood: str, energy_target: int = 3, used_ids: set[str] | None = None) -> MusicTrack | None:
    """Pick the best matching track for a clip mood. Prefers tracks not used by other clips yet."""
    import random

    if not tracks:
        return None
    used_ids = used_ids or set()
    candidates = [t for t in tracks if t.id not in used_ids] or list(tracks)
    scored: list[tuple[float, MusicTrack]] = []
    for t in candidates:
        score = 0.0
        if t.mood == mood:
            score += 4.0
        elif {t.mood, mood} <= {"energetic", "inspiring"} or {t.mood, mood} <= {"chill", "dramatic"}:
            score += 1.5
        score += max(0.0, 2.5 - abs((t.energy or 3) - energy_target) * 0.8)
        if t.id in used_ids:
            score -= 2.5
        scored.append((score + random.random() * 0.01, t))
    scored.sort(key=lambda st: -st[0])
    return scored[0][1]


def public_track(track: MusicTrack) -> dict[str, Any]:
    return {
        "id": track.id,
        "title": track.title,
        "artist": track.artist,
        "mood": track.mood if track.mood in MUSIC_MOODS else "chill",
        "energy": track.energy,
        "bpm": track.bpm,
        "duration_sec": track.duration_sec,
        "size_bytes": track.size_bytes,
        "filename": track.filename,
        "created_at": track.created_at,
    }
