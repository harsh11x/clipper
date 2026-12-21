"""Music library API. Tracks live in data/music; only the user's own files are used.

Reading the library is public (the Library page lists tracks). Adding, changing and deleting
tracks needs the admin token in the X-Admin-Token header (or Authorization: Bearer <token>).
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..core import storage
from ..core.media import MediaError, probe_audio_duration
from ..db import get_db
from ..models import MusicTrack, new_id
from ..pipeline.render.music import ensure_demo_music
from ..schemas import MUSIC_MOODS, MusicTrackFromBlob, MusicTrackOut, MusicTrackUpdate

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/music", tags=["music"])

AUDIO_EXTENSIONS = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")
MAX_TRACK_MB = 40
UPLOAD_CHUNK = 1024 * 1024


def require_admin(
    x_admin_token: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
) -> None:
    settings = get_settings()
    token = (x_admin_token or "").strip()
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if not token or token != settings.admin_token:
        raise HTTPException(status_code=401, detail="Admin token is missing or wrong.")


def _track_out(track: MusicTrack) -> MusicTrackOut:
    return MusicTrackOut(
        id=track.id,
        title=track.title,
        artist=track.artist,
        mood=track.mood if track.mood in MUSIC_MOODS else "chill",
        energy=track.energy,
        bpm=track.bpm,
        duration_sec=track.duration_sec,
        size_bytes=track.size_bytes,
        created_at=track.created_at,
    )


def _clean_text(value: str, fallback: str = "") -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", "", value or "").strip()
    return text[:200] or fallback


def _check_track_fields(mood: str, energy: int, bpm: float | None) -> tuple[str, int, float | None]:
    if mood not in MUSIC_MOODS:
        raise HTTPException(status_code=422, detail="Mood must be one of: " + ", ".join(MUSIC_MOODS))
    energy = max(1, min(5, int(energy)))
    if bpm is not None and not (20 <= bpm <= 300):
        raise HTTPException(status_code=422, detail="BPM must be between 20 and 300.")
    return mood, energy, bpm


@router.get("", response_model=list[MusicTrackOut])
def list_tracks(db: Session = Depends(get_db)) -> list[MusicTrackOut]:
    settings = get_settings()
    ensure_demo_music(db, settings)
    tracks = db.scalars(select(MusicTrack).order_by(MusicTrack.mood, MusicTrack.title)).all()
    return [_track_out(t) for t in tracks]


@router.get("/{track_id}/audio")
def track_audio(track_id: str, db: Session = Depends(get_db)):
    track = db.get(MusicTrack, track_id)
    if track is None:
        raise HTTPException(status_code=404, detail="Track not found.")
    path = get_settings().music_dir / track.filename
    if not path.exists() and storage.remote_enabled():
        try:
            info = storage.music_head(track.filename)
        except storage.StorageError as exc:
            log.warning("Could not look up music track %s in Blob: %s", track.id, exc)
            info = None
        if info is not None:
            return RedirectResponse(info["url"], status_code=307)
    if not path.exists():
        raise HTTPException(status_code=404, detail="The audio file is missing.")
    media = "audio/mpeg" if path.suffix.lower() == ".mp3" else "audio/wav" if path.suffix.lower() == ".wav" else "application/octet-stream"
    return FileResponse(path, media_type=media)


@router.post("", response_model=MusicTrackOut, status_code=201, dependencies=[Depends(require_admin)])
async def upload_track(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    artist: str = Form(default=""),
    mood: str = Form(default="chill"),
    energy: int = Form(default=3),
    bpm: float | None = Form(default=None),
    db: Session = Depends(get_db),
) -> MusicTrackOut:
    settings = get_settings()
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in AUDIO_EXTENSIONS:
        raise HTTPException(status_code=422, detail="Unsupported audio type. Use one of: " + ", ".join(AUDIO_EXTENSIONS))
    mood, energy, bpm = _check_track_fields(mood, energy, bpm)

    track_id = new_id()
    settings.music_dir.mkdir(parents=True, exist_ok=True)
    dest = settings.music_dir / f"{track_id}{suffix}"
    limit = MAX_TRACK_MB * 1024 * 1024
    size = 0
    try:
        with dest.open("wb") as out:
            while True:
                chunk = await file.read(UPLOAD_CHUNK)
                if not chunk:
                    break
                size += len(chunk)
                if size > limit:
                    raise HTTPException(status_code=413, detail=f"The track is larger than the {MAX_TRACK_MB} MB limit.")
                out.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    finally:
        await file.close()
    if size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail="The uploaded file is empty.")
    try:
        duration = probe_audio_duration(dest)
    except MediaError as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=422, detail=f"That file is not valid audio: {exc}") from exc
    if storage.remote_enabled(settings):
        # Vercel: the worker runs on another machine, so save the audio to Blob.
        try:
            storage.upload_music_file(dest, dest.name)
        except storage.StorageError as exc:
            dest.unlink(missing_ok=True)
            log.error("Could not save music track %s to Blob: %s", track_id, exc)
            raise HTTPException(status_code=502, detail="Could not save the track to cloud storage. Try again.") from exc

    track = MusicTrack(
        id=track_id,
        title=_clean_text(title, Path(file.filename or "Track").stem[:80] or "Untitled"),
        artist=_clean_text(artist),
        mood=mood,
        energy=energy,
        bpm=bpm,
        duration_sec=round(duration, 2),
        filename=dest.name,
        size_bytes=size,
    )
    db.add(track)
    db.commit()
    db.refresh(track)
    log.info("Added music track %s (%s)", track.id, track.title)
    return _track_out(track)


@router.post("/blob", response_model=MusicTrackOut, status_code=201, dependencies=[Depends(require_admin)])
def upload_track_from_blob(payload: MusicTrackFromBlob, db: Session = Depends(get_db)) -> MusicTrackOut:
    """Add a track the admin browser uploaded straight to Vercel Blob (files over 4.5 MB)."""
    settings = get_settings()
    if not storage.remote_enabled(settings):
        raise HTTPException(status_code=400, detail="Direct cloud uploads are not enabled on this server.")
    suffix = Path(payload.filename or "").suffix.lower()
    if suffix not in AUDIO_EXTENSIONS:
        raise HTTPException(status_code=422, detail="Unsupported audio type. Use one of: " + ", ".join(AUDIO_EXTENSIONS))
    mood, energy, bpm = _check_track_fields(payload.mood, payload.energy, payload.bpm)
    blob_url = payload.blob_url.strip()
    if not storage.is_public_blob_url(blob_url):
        raise HTTPException(status_code=422, detail="The uploaded audio link is not valid.")

    track_id = new_id()
    filename = f"{track_id}{suffix}"
    settings.music_dir.mkdir(parents=True, exist_ok=True)
    dest = settings.music_dir / filename
    try:
        info = storage.head(blob_url)
        if info is None:
            raise HTTPException(status_code=422, detail="The uploaded audio was not found. Upload it again.")
        size = int(info.get("size") or 0)
        if size <= 0:
            raise HTTPException(status_code=422, detail="The uploaded file is empty.")
        if size > MAX_TRACK_MB * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"The track is larger than the {MAX_TRACK_MB} MB limit.")
        storage.copy_to_music(blob_url, filename)
        storage.download(storage.music_key(filename), dest)
    except storage.StorageError as exc:
        log.error("Could not store uploaded music from Blob: %s", exc)
        raise HTTPException(status_code=502, detail="Could not save the track to cloud storage. Try again.") from exc
    try:
        duration = probe_audio_duration(dest)
    except MediaError as exc:
        dest.unlink(missing_ok=True)
        storage.delete_music_file(filename)
        raise HTTPException(status_code=422, detail=f"That file is not valid audio: {exc}") from exc
    # The browser's temporary upload is no longer needed (best effort).
    try:
        storage.delete([blob_url])
    except storage.StorageError:
        pass

    track = MusicTrack(
        id=track_id,
        title=_clean_text(payload.title, Path(payload.filename or "Track").stem[:80] or "Untitled"),
        artist=_clean_text(payload.artist),
        mood=mood,
        energy=energy,
        bpm=bpm,
        duration_sec=round(duration, 2),
        filename=filename,
        size_bytes=size,
    )
    db.add(track)
    db.commit()
    db.refresh(track)
    log.info("Added music track %s (%s) from Blob", track.id, track.title)
    return _track_out(track)


@router.patch("/{track_id}", response_model=MusicTrackOut, dependencies=[Depends(require_admin)])
def update_track(track_id: str, payload: MusicTrackUpdate, db: Session = Depends(get_db)) -> MusicTrackOut:
    track = db.get(MusicTrack, track_id)
    if track is None:
        raise HTTPException(status_code=404, detail="Track not found.")
    data = payload.model_dump(exclude_unset=True)
    if "title" in data and data["title"] is not None:
        track.title = _clean_text(data["title"], track.title)
    if "artist" in data and data["artist"] is not None:
        track.artist = _clean_text(data["artist"])
    if data.get("mood"):
        track.mood = data["mood"]
    if data.get("energy") is not None:
        track.energy = max(1, min(5, int(data["energy"])))
    if "bpm" in data:
        track.bpm = data["bpm"]
    db.commit()
    db.refresh(track)
    return _track_out(track)


@router.delete("/{track_id}", status_code=204, dependencies=[Depends(require_admin)])
def delete_track(track_id: str, db: Session = Depends(get_db)):
    track = db.get(MusicTrack, track_id)
    if track is None:
        raise HTTPException(status_code=404, detail="Track not found.")
    path = get_settings().music_dir / track.filename
    db.delete(track)
    db.commit()
    if path.exists():
        path.unlink(missing_ok=True)
    if storage.remote_enabled():
        storage.delete_music_file(track.filename)
    return None
