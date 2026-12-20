"""Input validation: URL sanitization, upload filename checks, admin auth."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit, urlunsplit

# Platforms we know how to ingest from. Subdomains (www., m., vm.) are accepted.
ALLOWED_HOST_SUFFIXES = (
    "youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "tiktok.com",
    "instagram.com",
    "facebook.com",
    "fb.watch",
    "twitter.com",
    "x.com",
    "vimeo.com",
    "twitch.tv",
    "dailymotion.com",
    "reddit.com",
    "streamable.com",
    "rumble.com",
    "bitchute.com",
)

DIRECT_MEDIA_EXTENSIONS = (".mp4", ".mov", ".mkv", ".webm", ".m4v")

ALLOWED_UPLOAD_EXTENSIONS = DIRECT_MEDIA_EXTENSIONS

_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")


class InvalidInputError(ValueError):
    """Raised when user input fails validation. The message is safe to show to the user."""


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


def _is_allowed_platform(host: str) -> bool:
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_HOST_SUFFIXES)


def sanitize_url(raw: str) -> str:
    """Validate and normalize a video URL. Raises InvalidInputError with a clear message.

    Rules:
    - http/https only, no credentials, no custom ports
    - host must be a public domain (no IP literals, no localhost, no single-label names)
    - host must be a known video platform, or the path must end in a video file extension
    """
    if not isinstance(raw, str):
        raise InvalidInputError("The link must be text.")
    value = raw.strip()
    if not value:
        raise InvalidInputError("Paste a video link first.")
    if len(value) > 2048:
        raise InvalidInputError("The link is too long.")
    if _CONTROL_RE.search(value) or any(ch.isspace() for ch in value):
        raise InvalidInputError("The link contains spaces or control characters.")

    if "://" not in value:
        value = "https://" + value

    try:
        parts = urlsplit(value)
    except ValueError as exc:
        raise InvalidInputError("That link is not valid.") from exc

    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise InvalidInputError("Only http and https links are supported.")
    if parts.username or parts.password:
        raise InvalidInputError("Links with a username or password are not allowed.")
    try:
        port = parts.port
    except ValueError as exc:
        raise InvalidInputError("That link has an invalid port.") from exc
    if port not in (None, 80, 443):
        raise InvalidInputError("Links with a custom port are not allowed.")

    host = (parts.hostname or "").lower().rstrip(".")
    if not host or len(host) > 253:
        raise InvalidInputError("That link has no valid host name.")
    if host == "localhost" or host.endswith(".localhost") or host.endswith(".local") or host.endswith(".internal"):
        raise InvalidInputError("Local and internal addresses are not allowed.")
    if _is_ip_literal(host) or not _HOST_RE.match(host):
        raise InvalidInputError("That link has no valid public host name.")

    path = parts.path or "/"
    path_lower = path.lower()
    if _is_allowed_platform(host):
        pass
    elif path_lower.endswith(DIRECT_MEDIA_EXTENSIONS):
        # Direct video file on a public domain. It is downloaded as-is.
        pass
    else:
        raise InvalidInputError("This link is not from a supported video platform.")

    # Drop fragments and keep a clean path/query. Default path to "/" for bare domains.
    normalized = urlunsplit((scheme if parts.scheme else "https", parts.netloc.lower(), path, parts.query, ""))
    return normalized


def safe_filename(name: str, *, max_len: int = 120) -> str:
    """Return a safe display filename (no path parts, no control characters)."""
    base = (name or "").replace("\\", "/").split("/")[-1]
    base = _CONTROL_RE.sub("", base).strip().strip(".")
    base = re.sub(r"[^A-Za-z0-9._ -]+", "_", base)
    base = re.sub(r"\s+", " ", base)
    return base[:max_len] or "video"


def upload_extension(filename: str) -> str:
    """Return a lowercase allowed media extension. Raises InvalidInputError otherwise."""
    name = safe_filename(filename).lower()
    for ext in ALLOWED_UPLOAD_EXTENSIONS:
        if name.endswith(ext):
            return ext
    raise InvalidInputError(
        "Unsupported file type. Upload one of: " + ", ".join(ALLOWED_UPLOAD_EXTENSIONS)
    )
