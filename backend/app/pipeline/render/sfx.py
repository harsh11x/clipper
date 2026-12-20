"""Tiny sound effects for jump cuts, generated locally with numpy (no downloads)."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 44100


def _write_mono(path: Path, samples: np.ndarray) -> None:
    data = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(data.tobytes())


def _whoosh(duration: float = 0.36, seed: int = 7) -> np.ndarray:
    """Soft filtered-noise whoosh with a swelling envelope."""
    rng = np.random.default_rng(seed)
    n = int(duration * SR)
    noise = rng.normal(0, 1, n).astype(np.float32)
    # Band-pass with an FFT mask: keep mid frequencies, roll off the highs for a softer sound.
    spectrum = np.fft.rfft(noise)
    freqs = np.fft.rfftfreq(n, 1.0 / SR)
    mask = np.exp(-((np.log(np.maximum(freqs, 1.0)) - np.log(1400.0)) ** 2) / (2 * 0.55 ** 2))
    filtered = np.fft.irfft(spectrum * mask, n).astype(np.float32)
    u = np.linspace(0, 1, n, dtype=np.float32)
    env = (np.sin(np.pi * np.minimum(1.0, u / 0.72) / 2) ** 2) * np.where(u > 0.72, np.maximum(0.0, 1 - (u - 0.72) / 0.28) ** 1.5, 1.0)
    out = filtered * env
    peak = float(np.max(np.abs(out))) or 1.0
    return (out / peak * 0.55).astype(np.float32)


def ensure_sfx(settings) -> Path:
    """Return the path to the whoosh sound effect, creating it on first use."""
    sfx_dir: Path = settings.data_dir / "sfx"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    whoosh = sfx_dir / "whoosh.wav"
    if not whoosh.exists():
        _write_mono(whoosh, _whoosh())
    return whoosh
