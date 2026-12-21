from __future__ import annotations

import os
import tempfile
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _default_data_dir() -> Path:
    """Local disk for data. On Vercel the only writable place is a temporary /tmp folder."""
    if os.environ.get("VERCEL"):
        return Path(tempfile.gettempdir()) / "clipforge"
    return PROJECT_ROOT / "data"


class Settings(BaseSettings):
    """App settings. Values come from environment variables or the root .env file."""

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "ClipForge"
    data_dir: Path = Field(default_factory=_default_data_dir)
    # Empty = SQLite file in data_dir (local dev). Docker Compose and Vercel set Postgres.
    database_url: str = ""
    # Empty = local Redis. On Vercel set REDIS_URL (Upstash) or connect it as KV_URL.
    redis_url: str = ""
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"

    # File storage: "auto" uses Vercel Blob when BLOB_READ_WRITE_TOKEN is set, else the local disk.
    # "local" forces the local disk; "vercel" forces Vercel Blob.
    storage_backend: str = "auto"
    # Must match the Blob store access mode (public stores are needed for direct browser uploads).
    blob_access: str = "public"
    # Transcription
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_cpu_threads: int = 0  # 0 = let CTranslate2 decide

    # LLM (optional in milestone 1; used from milestone 2 on)
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-5"

    # Admin (music library page)
    admin_token: str = "change-me"

    # Highlights (LLM is optional; without ANTHROPIC_API_KEY a heuristic score is used)
    llm_max_candidates: int = 48
    llm_batch_size: int = 12

    # Render
    render_fps: int = 30
    render_crf: int = 21
    render_preset: str = "veryfast"
    music_volume: float = 0.24
    demo_music: bool = True

    # Source video cap: downloads and uploads are never kept above 1080p
    max_download_height: int = 1080

    # Limits
    max_upload_mb: int = 2048
    rate_limit_jobs_per_hour: int = 20
    rate_limit_uploads_per_hour: int = 10
    rate_limit_requests_per_minute: int = 240

    # Jobs
    celery_eager: bool = False
    max_stage_retries: int = 3
    stale_job_seconds: int = 900

    @property
    def configured_redis_url(self) -> str:
        """REDIS_URL or the Vercel Marketplace Redis variable, or "" when none is set."""
        if self.redis_url:
            return self.redis_url
        for name in ("KV_URL", "UPSTASH_REDIS_URL"):
            value = os.environ.get(name)
            if value and value.startswith("redis"):
                return value
        return ""

    @property
    def resolved_redis_url(self) -> str:
        """Configured Redis URL, or a local Redis for development."""
        return self.configured_redis_url or "redis://127.0.0.1:6379/0"

    @property
    def sqlalchemy_url(self) -> str:
        if self.database_url:
            url = self.database_url
            if url.startswith("postgres://"):
                url = "postgresql+psycopg://" + url[len("postgres://"):]
            elif url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://"):]
            return url
        return f"sqlite:///{self.jobs_db_path}"

    @property
    def jobs_db_path(self) -> Path:
        return self.data_dir / "clipforge.db"

    @property
    def jobs_dir(self) -> Path:
        return self.data_dir / "jobs"

    @property
    def music_dir(self) -> Path:
        return self.data_dir / "music"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
