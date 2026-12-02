"""In-process sliding-window rate limiting.

Active only when ``settings.rate_limiting_active`` is true (production by
default). The limiter is per-process; that is sufficient for the single-host,
fewer-than-20-user deployment target and avoids a Redis dependency.
"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from typing import Deque, Dict, Tuple

from fastapi import HTTPException, Request, status

from core.config import settings


class RateLimiter:
    def __init__(self) -> None:
        self._hits: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)

    def check(self, scope: str, identifier: str, limit: int, window_seconds: int = 60) -> None:
        if not settings.rate_limiting_active:
            return
        now = time.monotonic()
        bucket = self._hits[(scope, identifier)]
        cutoff = now - window_seconds
        while bucket and bucket[0] < cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            retry_after = max(1, int(window_seconds - (now - bucket[0])))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "error": "rate_limited",
                    "message": f"Too many requests. Try again in {retry_after} seconds.",
                },
                headers={"Retry-After": str(retry_after)},
            )
        bucket.append(now)


rate_limiter = RateLimiter()


def client_key(request: Request, user_id: str | None = None) -> str:
    if user_id:
        return f"user:{user_id}"
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return f"ip:{forwarded.split(',')[0].strip()}"
    return f"ip:{request.client.host if request.client else 'unknown'}"
