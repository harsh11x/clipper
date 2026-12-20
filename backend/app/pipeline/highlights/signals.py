"""Audio and visual signals for highlight scoring.

- Audio: RMS energy curve, speech activity, and a laugh-like burst heuristic (from a 16 kHz mono WAV).
- Video: scene change times from FFmpeg's scene score filter on a small downscaled stream.
"""

from __future__ import annotations

import logging
import re
import subprocess
import wave
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger(__name__)

_PTS_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")

HOP_SEC = 0.5


def analyze_audio(wav_path: Path, hop: float = HOP_SEC) -> dict[str, Any]:
    """Return an energy curve (0.5 s bins) and helper stats. Never raises on odd input."""
    empty: dict[str, Any] = {
        "hop": hop,
        "energy": [],
        "speech": [],
        "laugh_times": [],
        "energy_mean": 0.0,
        "energy_std": 1.0,
        "duration": 0.0,
    }
    try:
        with wave.open(str(wav_path), "rb") as wf:
            sr = wf.getframerate()
            channels = wf.getnchannels()
            raw = wf.readframes(wf.getnframes())
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            samples = samples.reshape(-1, channels).mean(axis=1)
    except Exception as exc:
        log.warning("Audio analysis could not read %s: %s", wav_path, exc)
        return empty
    if samples.size == 0 or sr <= 0:
        return empty

    duration = samples.size / sr
    step = max(1, int(sr * hop))
    n_bins = int(np.ceil(samples.size / step))
    energy = np.zeros(n_bins, dtype=np.float32)
    for i in range(n_bins):
        chunk = samples[i * step : (i + 1) * step]
        if chunk.size:
            energy[i] = float(np.sqrt(np.mean(chunk * chunk)))

    # Normalize to 0..1 relative to the loudest part (robust to quiet recordings).
    peak = float(np.percentile(energy, 99)) if n_bins else 0.0
    norm = np.clip(energy / (peak + 1e-9), 0.0, 1.0)
    speech = (norm > 0.12).astype(np.float32)

    # Laugh-like bursts: fine windows (0.2 s) with high energy, broadband high-frequency content
    # and strong amplitude modulation compared with the local average.
    laugh_times: list[float] = []
    fine = max(1, int(sr * 0.2))
    fine_n = samples.size // fine
    if fine_n > 8:
        frames = samples[: fine_n * fine].reshape(fine_n, fine)
        fine_rms = np.sqrt(np.mean(frames * frames, axis=1)) + 1e-9
        fine_norm = fine_rms / (float(np.percentile(energy, 99)) + 1e-9)
        # high frequency ratio from the FFT of each fine window
        spectrum = np.abs(np.fft.rfft(frames * np.hanning(fine), axis=1)) ** 2
        freqs = np.fft.rfftfreq(fine, 1.0 / sr)
        total = spectrum.sum(axis=1) + 1e-12
        hf = spectrum[:, freqs >= 3500].sum(axis=1) / total
        win_frames = max(3, int(1.0 / 0.2))  # local 1 s context
        for k in range(fine_n):
            lo = max(0, k - win_frames)
            hi = min(fine_n, k + win_frames + 1)
            local_mean = float(fine_norm[lo:hi].mean())
            if fine_norm[k] > 0.45 and fine_norm[k] > local_mean * 1.45 and hf[k] > 0.22:
                t = k * 0.2
                if not laugh_times or t - laugh_times[-1] > 0.8:
                    laugh_times.append(round(t, 2))

    return {
        "hop": hop,
        "energy": [round(float(v), 4) for v in norm],
        "speech": [round(float(v), 2) for v in speech],
        "laugh_times": laugh_times,
        "energy_mean": round(float(norm.mean()), 4) if n_bins else 0.0,
        "energy_std": round(float(norm.std()) + 1e-4, 4) if n_bins else 1.0,
        "duration": round(duration, 3),
    }


def detect_scene_changes(source: Path, duration: float, *, timeout: float = 240.0) -> list[float]:
    """Return scene-cut timestamps (seconds). Small, low-fps pass keeps memory and time low."""
    if duration > 9000:  # over 2.5 hours: skip, the other signals are enough
        return []
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-loglevel", "info", "-i", str(source), "-an",
        "-vf", "fps=2,scale=160:-2,select='gt(scene,0.30)',showinfo", "-f", "null", "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
    except (subprocess.TimeoutExpired, OSError) as exc:
        log.warning("Scene detection skipped: %s", exc)
        return []
    times: list[float] = []
    for line in (proc.stderr or "").splitlines():
        if "showinfo" not in line:
            continue
        m = _PTS_RE.search(line)
        if m:
            try:
                times.append(round(float(m.group(1)), 2))
            except ValueError:
                continue
    return times
