"""Shared pipeline types: errors, stage context, progress math."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from ..config import Settings
from ..models import Job, StageRun, utcnow

log = logging.getLogger(__name__)

# Internal stage order. UI groups map onto these.
STAGES: list[str] = ["ingest", "transcribe", "highlights", "reframe", "edit", "render"]

STAGE_LABELS: dict[str, str] = {
    "ingest": "Downloading",
    "transcribe": "Transcribing",
    "highlights": "Finding highlights",
    "reframe": "Reframing",
    "edit": "Editing",
    "render": "Rendering",
}

# Relative cost of each stage, used for the overall progress bar.
STAGE_WEIGHTS: dict[str, float] = {
    "ingest": 30.0,
    "transcribe": 25.0,
    "highlights": 8.0,
    "reframe": 7.0,
    "edit": 10.0,
    "render": 20.0,
}


class ClipForgeError(Exception):
    """An error with a user-facing message."""

    retryable = False

    def __init__(self, message: str, *, retryable: bool | None = None):
        super().__init__(message)
        self.message = message
        if retryable is not None:
            self.retryable = retryable


class PermanentError(ClipForgeError):
    retryable = False


class TransientError(ClipForgeError):
    retryable = True


@dataclass
class StageContext:
    """Everything a stage function needs."""

    job_id: str
    settings: Settings
    db: Session
    job: Job
    stage: str
    run: StageRun
    job_dir: Path
    _last_write: float = field(default=0.0, repr=False)
    _last_value: float = field(default=-1.0, repr=False)

    @property
    def work_dir(self) -> Path:
        """Folder for temporary files. Deleted when the stage ends."""
        return self.job_dir / "tmp" / self.stage

    def progress(self, value: float, message: str | None = None, *, force: bool = False) -> None:
        """Save stage progress (0..1) and an optional status line to the database."""
        value = max(0.0, min(1.0, float(value)))
        now = time.monotonic()
        if not force and now - self._last_write < 0.6 and abs(value - self._last_value) < 0.015 and message == self.run.message:
            return
        self.run.progress = round(value, 4)
        if message is not None:
            self.run.message = message
        self.run.updated_at = utcnow()
        from .runner import compute_overall_progress  # local import avoids a circular import

        self.job.progress = compute_overall_progress(self.db, self.job)
        self.job.updated_at = utcnow()
        self.db.commit()
        self._last_write = now
        self._last_value = value
