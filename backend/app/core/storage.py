"""File storage: local disk (default) or Vercel Blob (when deployed on Vercel).

On Vercel the API function and the worker daemon do not share a disk, and
functions only have a small, temporary /tmp. When a Blob store is connected
(BLOB_READ_WRITE_TOKEN is set, or STORAGE_BACKEND=vercel), job files and music
are stored in Vercel Blob and copied to the local DATA_DIR only while a stage
runs. The API then redirects media requests to the public Blob URLs.

Without a token nothing changes: every file stays on the local disk under
DATA_DIR, so local development and Docker Compose work as before.
"""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..config import Settings, get_settings

log = logging.getLogger(__name__)

JOB_MANIFEST = ".blob-sync.json"
MULTIPART_THRESHOLD = 8 * 1024 * 1024  # use multipart uploads for files of 8 MB and more
MAX_PART_BYTES = 16 * 1024 * 1024

_SOURCE_NAME_RE = re.compile(r"^source\.[A-Za-z0-9]{1,8}$")
_SOURCE_SKIP_SUFFIXES = (".part", ".json", ".wav", ".tmp")
_BLOB_HOST_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.public\.blob\.vercel-storage\.com$")


class StorageError(RuntimeError):
    """Raised when Vercel Blob cannot be reached or a transfer fails."""


# ---------------------------------------------------------------------------
# Configuration helpers
# ---------------------------------------------------------------------------


def _token_present() -> bool:
    return bool(os.environ.get("BLOB_READ_WRITE_TOKEN") or os.environ.get("VERCEL_BLOB_READ_WRITE_TOKEN"))


def remote_enabled(settings: Settings | None = None) -> bool:
    """True when files should live in Vercel Blob instead of the local disk."""
    settings = settings or get_settings()
    mode = (settings.storage_backend or "auto").strip().lower()
    if mode == "local":
        return False
    if mode == "vercel":
        return True
    return _token_present()


def _blob():
    try:
        from vercel.blob import sync as blob
    except ImportError as exc:  # pragma: no cover - only when dependencies are missing
        raise StorageError("The vercel-blob package is not installed on this server.") from exc
    return blob


def _access() -> str:
    return "private" if (get_settings().blob_access or "public").strip().lower() == "private" else "public"


def _is_not_found(exc: Exception) -> bool:
    return isinstance(exc, FileNotFoundError) or type(exc).__name__ == "BlobNotFoundError"


def _guess_type(path: Path | None, content_type: str | None) -> str | None:
    if content_type:
        return content_type
    if path is None:
        return None
    guess, _ = mimetypes.guess_type(path.name)
    return guess


def is_public_blob_url(url: str) -> bool:
    """True for an https URL of a public Vercel Blob store (no credentials, no tricks)."""
    if not isinstance(url, str) or len(url) > 1024 or any(ch.isspace() or ord(ch) < 32 for ch in url):
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username or parts.password or parts.port not in (None, 443):
        return False
    host = (parts.hostname or "").lower()
    if not _BLOB_HOST_RE.match(host) or not host.split(".", 1)[0] or ".." in parts.path:
        return False
    return bool(parts.path and parts.path != "/")


def music_key(filename: str) -> str:
    return f"music/{Path(filename).name}"


def job_prefix(job_id: str) -> str:
    return f"jobs/{job_id}/"


def job_rel_key(job_id: str, rel: str) -> str:
    return job_prefix(job_id) + rel.lstrip("/")


# ---------------------------------------------------------------------------
# Low-level Blob operations
# ---------------------------------------------------------------------------


def put_bytes(pathname: str, data: bytes, content_type: str | None = None) -> str:
    blob = _blob()
    try:
        res = blob.put_blob(
            pathname, data, access=_access(), content_type=content_type,
            add_random_suffix=False, allow_overwrite=True,
        )
        return res.url
    except Exception as exc:
        raise StorageError(f"Could not upload {pathname} to Vercel Blob: {exc}") from exc


def put_file(local_path: Path, pathname: str, content_type: str | None = None) -> str:
    """Upload one local file to Blob. Large files use a multipart upload."""
    blob = _blob()
    ctype = _guess_type(local_path, content_type)
    size = local_path.stat().st_size
    try:
        if size >= MULTIPART_THRESHOLD:
            with blob.multipart_upload_blob(
                pathname, access=_access(), content_type=ctype,
                add_random_suffix=False, allow_overwrite=True,
            ) as upload:
                with local_path.open("rb") as fh:
                    while True:
                        chunk = fh.read(MAX_PART_BYTES)
                        if not chunk:
                            break
                        upload.upload_part(chunk)
            return upload.result.url
        with local_path.open("rb") as fh:
            res = blob.put_blob(
                pathname, fh, access=_access(), content_length=size, content_type=ctype,
                add_random_suffix=False, allow_overwrite=True,
            )
        return res.url
    except Exception as exc:
        raise StorageError(f"Could not upload {pathname} to Vercel Blob: {exc}") from exc


def head(target: str) -> dict[str, Any] | None:
    """Metadata for a blob (url, download_url, pathname, size), or None when it does not exist."""
    blob = _blob()
    try:
        info = blob.head_blob(target)
    except Exception as exc:
        if _is_not_found(exc):
            return None
        raise StorageError(f"Could not read blob info for {target}: {exc}") from exc
    return {
        "url": info.url,
        "download_url": getattr(info, "download_url", info.url),
        "pathname": info.pathname,
        "size": info.size,
    }


def exists(target: str) -> bool:
    return head(target) is not None


def get_bytes(target: str) -> bytes | None:
    blob = _blob()
    try:
        return blob.get_blob(target, access=_access()).body
    except Exception as exc:
        if _is_not_found(exc):
            return None
        raise StorageError(f"Could not download {target} from Vercel Blob: {exc}") from exc


def download(target: str, dest: Path) -> bool:
    """Stream a blob to a local file. Returns False when the blob does not exist."""
    blob = _blob()
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        with blob.stream_blob(target, access=_access()) as dl, tmp.open("wb") as out:
            for chunk in dl:
                out.write(chunk)
        tmp.replace(dest)
        return True
    except Exception as exc:
        tmp.unlink(missing_ok=True)
        if _is_not_found(exc):
            return False
        raise StorageError(f"Could not download {target} from Vercel Blob: {exc}") from exc


def delete(targets: list[str]) -> None:
    """Delete blobs by pathname or URL. Missing blobs are ignored."""
    blob = _blob()
    items = [t for t in targets if t]
    try:
        for i in range(0, len(items), 500):
            blob.delete_blob(items[i:i + 500])
    except Exception as exc:
        raise StorageError(f"Could not delete files from Vercel Blob: {exc}") from exc


def list_prefix(prefix: str) -> list[dict[str, Any]]:
    blob = _blob()
    try:
        return [
            {"pathname": b.pathname, "size": b.size, "url": b.url}
            for b in blob.query_blobs(prefix=prefix)
        ]
    except Exception as exc:
        raise StorageError(f"Could not list files under {prefix}: {exc}") from exc


def copy(src: str, dest_pathname: str, content_type: str | None = None) -> str:
    blob = _blob()
    try:
        res = blob.copy_blob(
            src, dest_pathname, access=_access(), content_type=content_type,
            add_random_suffix=False, allow_overwrite=True,
        )
        return res.url
    except Exception as exc:
        raise StorageError(f"Could not copy a file in Vercel Blob: {exc}") from exc


# ---------------------------------------------------------------------------
# Job files: copy between the local job folder and Blob
# ---------------------------------------------------------------------------


def pull_job(job_id: str, job_dir: Path) -> int:
    """Download job files that are missing (or different) on the local disk."""
    prefix = job_prefix(job_id)
    job_dir.mkdir(parents=True, exist_ok=True)
    downloaded = 0
    for item in list_prefix(prefix):
        pathname = str(item["pathname"])
        rel = pathname[len(prefix):] if pathname.startswith(prefix) else ""
        if not rel or rel.startswith("tmp/") or rel.endswith(JOB_MANIFEST):
            continue
        if ".." in Path(rel).parts:
            continue
        dest = job_dir / rel
        try:
            if dest.exists() and dest.stat().st_size == int(item.get("size") or -1):
                continue
        except OSError:
            pass
        if download(pathname, dest):
            downloaded += 1
    return downloaded


def _iter_job_files(job_dir: Path):
    for path in sorted(job_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(job_dir).as_posix()
        if rel.startswith("tmp/") or rel == JOB_MANIFEST or path.name.endswith(".part") or path.name.endswith(".tmp"):
            continue
        yield path, rel


def push_job(job_id: str, job_dir: Path) -> int:
    """Upload new or changed job files to Blob (skips tmp/ and unchanged files)."""
    manifest_path = job_dir / JOB_MANIFEST
    manifest: dict[str, list[int]] = {}
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            manifest = {}
    prefix = job_prefix(job_id)
    uploaded = 0
    for path, rel in _iter_job_files(job_dir):
        try:
            stat = path.stat()
        except OSError:
            continue
        signature = [stat.st_size, stat.st_mtime_ns]
        if manifest.get(rel) == signature:
            continue
        put_file(path, prefix + rel)
        manifest[rel] = signature
        uploaded += 1
        # Save after every file so an interrupted run does not upload it again.
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    if uploaded:
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    return uploaded


def job_prefix_entries(job_id: str) -> list[dict[str, Any]]:
    prefix = job_prefix(job_id)
    out: list[dict[str, Any]] = []
    for item in list_prefix(prefix):
        pathname = str(item["pathname"])
        rel = pathname[len(prefix):] if pathname.startswith(prefix) else ""
        if not rel:
            continue
        out.append({"pathname": pathname, "rel": rel, "size": int(item.get("size") or 0), "url": item.get("url")})
    return out


def job_has_source(job_id: str) -> bool:
    """True when a downloaded/uploaded source video is stored for this job."""
    prefix = job_prefix(job_id)
    for item in list_prefix(prefix):
        rel = str(item["pathname"])[len(prefix):]
        if "/" in rel:
            continue
        if _SOURCE_NAME_RE.match(rel) and not rel.lower().endswith(_SOURCE_SKIP_SUFFIXES):
            return True
    return False


def job_file_exists(job_id: str, rel: str) -> bool:
    return exists(job_rel_key(job_id, rel))


def job_json(job_id: str, rel: str) -> Any | None:
    data = get_bytes(job_rel_key(job_id, rel))
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def delete_job_artifacts(job_id: str) -> None:
    """Remove rendered clips, reframe/edit plans, transcript-derived files and ZIP for a job."""
    targets: list[str] = []
    for item in job_prefix_entries(job_id):
        rel = item["rel"]
        if rel.startswith(("clips/", "reframe/", "edit/", "captions/")) or rel in ("clips.zip", "clips.json"):
            targets.append(item["pathname"])
    if targets:
        delete(targets)


def delete_job_blob(job_id: str) -> None:
    targets = [item["pathname"] for item in job_prefix_entries(job_id)]
    if targets:
        delete(targets)


# ---------------------------------------------------------------------------
# Music library files
# ---------------------------------------------------------------------------


def music_exists(filename: str) -> bool:
    return exists(music_key(filename))


def music_head(filename: str) -> dict[str, Any] | None:
    return head(music_key(filename))


def upload_music_file(local_path: Path, filename: str) -> str:
    return put_file(local_path, music_key(filename))


def copy_to_music(src_url: str, filename: str, content_type: str | None = None) -> str:
    return copy(src_url, music_key(filename), content_type=content_type)


def delete_music_file(filename: str) -> None:
    try:
        delete([music_key(filename)])
    except StorageError as exc:
        log.warning("Could not delete music file %s from Vercel Blob: %s", filename, exc)


def localize_music(settings: Settings, filenames: list[str]) -> None:
    """Make sure the given music files exist in the local music folder."""
    if not remote_enabled(settings):
        return
    settings.music_dir.mkdir(parents=True, exist_ok=True)
    for name in filenames:
        if not name:
            continue
        dest = settings.music_dir / Path(name).name
        if dest.exists() and dest.stat().st_size > 0:
            continue
        try:
            ok = download(music_key(dest.name), dest)
        except StorageError as exc:
            log.warning("Could not download music track %s: %s", dest.name, exc)
            continue
        if not ok:
            log.warning("Music track %s is not in Vercel Blob; skipping it", dest.name)
