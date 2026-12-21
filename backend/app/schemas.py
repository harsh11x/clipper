from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_serializer, model_validator

CAPTION_STYLES = ["hormozi", "pop", "neon", "minimal", "karaoke", "boxed", "outline", "gradient"]
ASPECT_RATIOS = ["9:16", "16:9", "1:1", "4:5"]
MUSIC_MOODS = ["energetic", "chill", "dramatic", "funny", "inspiring"]
OUTPUT_SIZES: dict[str, tuple[int, int]] = {
    "9:16": (1080, 1920),
    "4:5": (1080, 1350),
    "1:1": (1080, 1080),
    "16:9": (1920, 1080),
}


def iso_utc(value: datetime | None) -> str | None:
    """Serialize datetimes as UTC with a 'Z' suffix, even when the DB returns naive values."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class JobOptions(BaseModel):
    """Advanced settings. The defaults must give a good result with no changes."""

    caption_style: Literal[tuple(CAPTION_STYLES)] = "hormozi"  # type: ignore[valid-type]
    min_clip_sec: int = Field(default=20, ge=10, le=60)
    max_clip_sec: int = Field(default=60, ge=20, le=120)
    num_clips: int = Field(default=8, ge=1, le=15)
    music_enabled: bool = True
    aspect_ratio: Literal[tuple(ASPECT_RATIOS)] = "9:16"  # type: ignore[valid-type]

    @model_validator(mode="after")
    def _check_length_range(self) -> JobOptions:
        if self.min_clip_sec >= self.max_clip_sec:
            raise ValueError("min_clip_sec must be smaller than max_clip_sec")
        if self.max_clip_sec - self.min_clip_sec < 5:
            raise ValueError("Clip length range must be at least 5 seconds wide")
        return self


class JobCreate(BaseModel):
    url: str = Field(min_length=8, max_length=2048)
    rights_confirmed: bool
    options: JobOptions = Field(default_factory=JobOptions)


class ReprocessRequest(BaseModel):
    """Optional new settings for an existing job. Missing = keep the current options."""

    options: JobOptions | None = None


class BlobUploadRequest(BaseModel):
    """A video the browser already uploaded straight to Vercel Blob."""

    blob_url: str = Field(min_length=10, max_length=1024)
    filename: str = Field(min_length=1, max_length=255)
    rights_confirmed: bool
    options: JobOptions = Field(default_factory=JobOptions)


class MusicTrackFromBlob(BaseModel):
    """An audio track the admin browser already uploaded straight to Vercel Blob."""

    blob_url: str = Field(min_length=10, max_length=1024)
    filename: str = Field(default="", max_length=255)
    title: str = Field(default="", max_length=200)
    artist: str = Field(default="", max_length=200)
    mood: str = "chill"
    energy: int = 3
    bpm: float | None = None


class StageOut(BaseModel):
    stage: str
    label: str
    status: str
    progress: float
    message: str | None = None
    error: str | None = None
    attempts: int = 0
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @field_serializer("started_at", "finished_at")
    def _serialize_times(self, value: datetime | None) -> str | None:
        return iso_utc(value)


class JobOut(BaseModel):
    id: str
    source_type: str
    source_url: str | None
    source_filename: str | None
    title: str | None
    duration_sec: float | None
    width: int | None
    height: int | None
    fps: float | None
    rights_confirmed: bool
    options: JobOptions
    status: str
    current_stage: str | None
    progress: float
    error: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime
    stages: list[StageOut]
    clips: list["ClipOut"] = Field(default_factory=list)

    @field_serializer("created_at", "started_at", "completed_at", "updated_at")
    def _serialize_times(self, value: datetime | None) -> str | None:
        return iso_utc(value)


class ClipOut(BaseModel):
    id: str
    index: int
    title: str
    description: str
    hashtags: list[str]
    hook: str
    mood: str
    score: float
    scores: dict[str, float]
    start_sec: float
    end_sec: float
    duration_sec: float
    status: str
    error: str | None = None
    width: int | None = None
    height: int | None = None
    music_title: str | None = None


class MusicTrackOut(BaseModel):
    id: str
    title: str
    artist: str
    mood: str
    energy: int
    bpm: float | None = None
    duration_sec: float
    size_bytes: int = 0
    created_at: datetime

    @field_serializer("created_at")
    def _serialize_times(self, value: datetime | None) -> str | None:
        return iso_utc(value)


class MusicTrackUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    artist: str | None = Field(default=None, max_length=200)
    mood: Literal[tuple(MUSIC_MOODS)] | None = None  # type: ignore[valid-type]
    energy: int | None = Field(default=None, ge=1, le=5)
    bpm: float | None = Field(default=None, ge=20, le=300)


class UploadResult(BaseModel):
    job: JobOut


class ErrorOut(BaseModel):
    detail: Any


JobOut.model_rebuild()
