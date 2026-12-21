"""Simple fixed-window rate limiting backed by Redis."""

from __future__ import annotations

import logging

import redis
from fastapi import HTTPException, Request

from ..config import get_settings

log = logging.getLogger(__name__)

_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(get_settings().resolved_redis_url, socket_connect_timeout=1, socket_timeout=1)
    return _client


def client_ip(request: Request) -> str:
    # The app is expected to run behind one trusted proxy (Next.js / nginx) in prod.
    # Use the first X-Forwarded-For entry if present, else the socket address.
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()[:64] or "unknown"
    return (request.client.host if request.client else "unknown")[:64]


def enforce(scope: str, limit: int, window_sec: int, request: Request) -> None:
    """Raise HTTP 429 when the caller is over the limit for this scope."""
    key = f"cf:rl:{scope}:{client_ip(request)}:{window_sec}"
    try:
        r = _redis()
        pipe = r.pipeline()
        pipe.incr(key)
        pipe.expire(key, window_sec, nx=True)
        count = int(pipe.execute()[0])
    except Exception as exc:  # Redis down: do not block the whole app, but log it.
        log.warning("Rate limiter unavailable: %s", exc)
        return
    if count > limit:
        retry_after = window_sec
        raise HTTPException(
            status_code=429,
            detail=f"Too many requests. Try again in about {max(1, retry_after // 60)} minute(s).",
            headers={"Retry-After": str(retry_after)},
        )
