"""Request rate limits (SEC: brute force and AI-cost abuse).

A sliding-window counter kept in this process's memory. Each limited route
names a bucket ("login", "ai", "upload"); the key is the signed-in user
when the request carries a valid access token, otherwise the client IP.
Over the limit the route answers 429 with a Retry-After header.

Memory only, on purpose: the app runs as one process. Several workers or
servers would each count separately; a shared store (Redis) would be the
next step and is not built.

    from app.core.rate_limit import limit

    @router.post("/login", dependencies=[limit("login")])
"""

from __future__ import annotations

import math
import threading
import time
from collections import defaultdict, deque

from fastapi import Depends, Request

from app.core.config import settings
from app.core.exceptions import RateLimited


def parse_rule(rule: str) -> tuple[int, int]:
    """'10/60' -> (10 requests, 60 seconds)."""
    count, _, seconds = rule.partition("/")
    return int(count), int(seconds or 60)


def _rules() -> dict[str, str]:
    return {
        "login": settings.RATE_LIMIT_LOGIN,
        "ai": settings.RATE_LIMIT_AI,
        "upload": settings.RATE_LIMIT_UPLOAD,
    }


class SlidingWindowLimiter:
    """In-memory, per-process sliding-window request counter keyed by an arbitrary string."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str, max_hits: int, window: int, now: float | None = None) -> float:
        """Record one hit for key. Returns 0 if allowed, otherwise the
        seconds until the oldest hit in the window expires."""
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and hits[0] <= now - window:
                hits.popleft()
            if len(hits) >= max_hits:
                return max(hits[0] + window - now, 0.001)
            hits.append(now)
            return 0.0

    def reset(self) -> None:
        """Clear all tracked hits for every key (used by tests)."""
        with self._lock:
            self._hits.clear()


limiter = SlidingWindowLimiter()


def client_key(request: Request) -> str:
    """The signed-in user's id if the access token is valid, else the IP.
    Decoding the token here costs no database call."""
    from app.core.cookies import ACCESS_COOKIE
    from app.core.security import decode_token

    auth = request.headers.get("authorization", "")
    bearer = auth[7:] if auth.lower().startswith("bearer ") else None
    token = request.cookies.get(ACCESS_COOKIE) or bearer
    if token:
        try:
            payload = decode_token(token)
            if payload.get("kind") == "access" and payload.get("sub"):
                return f"user:{payload['sub']}"
        except Exception:  # noqa: BLE001 — a bad token is limited by IP instead
            pass
    # Only the socket address: X-Forwarded-For is set by the client unless a
    # trusted proxy rewrites it, so trusting it would let anyone pick a new key.
    return f"ip:{request.client.host if request.client else 'unknown'}"


def limit(bucket: str):
    """A route dependency that enforces the named bucket's rule."""

    def _dependency(request: Request) -> None:
        if not settings.RATE_LIMIT_ENABLED:
            return
        max_hits, window = parse_rule(_rules()[bucket])
        wait = limiter.check(f"{bucket}:{client_key(request)}", max_hits, window)
        if wait:
            raise RateLimited(retry_after=math.ceil(wait))

    return Depends(_dependency)
