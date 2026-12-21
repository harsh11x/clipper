from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.jobs import active_stages, router as jobs_router
from .api.music import router as music_router
from .config import get_settings
from .core import storage
from .db import SessionLocal, init_db
from .pipeline.render.music import ensure_demo_music
from .pipeline.render.sfx import ensure_sfx
from .pipeline.stages import import_stages

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("clipforge")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    settings.jobs_dir.mkdir(parents=True, exist_ok=True)
    settings.music_dir.mkdir(parents=True, exist_ok=True)
    try:
        import_stages()
    except ImportError as exc:
        # Vercel API function: only the worker image installs the media pipeline packages.
        log.info("Pipeline extras are not installed in this process (%s); the worker runs the stages.", exc)
    init_db()
    try:
        ensure_sfx(settings)
        # On Vercel the library is created on first use instead of on every cold start.
        if not storage.remote_enabled(settings):
            with SessionLocal() as db:
                ensure_demo_music(db, settings)
    except Exception as exc:  # music is optional; never block startup
        log.warning("Could not prepare music/sfx assets: %s", exc)
    log.info("ClipForge API ready. data_dir=%s stages=%s", settings.data_dir, active_stages())
    yield


app = FastAPI(title="ClipForge API", version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_settings().cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(jobs_router)
app.include_router(music_router)


@app.get("/api/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "version": "0.1.0",
        "stages": active_stages(),
        "whisper_model": settings.whisper_model,
        "llm_configured": bool(settings.anthropic_api_key),
        "music_demo": settings.demo_music,
        "remote_storage": storage.remote_enabled(settings),
        "storage_backend": "vercel-blob" if storage.remote_enabled(settings) else "local",
        "database": "postgres" if settings.database_url else "sqlite",
        "redis_configured": bool(settings.configured_redis_url),
    }
