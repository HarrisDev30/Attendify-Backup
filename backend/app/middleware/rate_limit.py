"""Lightweight per-IP sliding-window rate limiter for auth and sensitive endpoints."""

from __future__ import annotations

import asyncio
import time
from collections import deque

from fastapi import HTTPException, Request, status

_MAX_BUCKETS = 4096
_buckets: dict[str, deque[float]] = {}
_lock = asyncio.Lock()


def _client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip")
    if cf_ip:
        return cf_ip.strip()
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def rate_limit(max_requests: int, window_seconds: int, key_prefix: str):
    """FastAPI dependency enforcing at most `max_requests` per `window_seconds` per IP."""

    async def _limiter(request: Request) -> None:
        now = time.monotonic()
        cutoff = now - window_seconds
        bucket_key = f"{key_prefix}:{_client_ip(request)}"

        async with _lock:
            if len(_buckets) >= _MAX_BUCKETS:
                stale_keys = [
                    k for k, q in _buckets.items() if not q or q[-1] <= cutoff
                ]
                for k in stale_keys:
                    _buckets.pop(k, None)
                while len(_buckets) >= _MAX_BUCKETS:
                    _buckets.pop(next(iter(_buckets)), None)

            dq = _buckets.get(bucket_key)
            if dq is None:
                dq = deque()
                _buckets[bucket_key] = dq

            while dq and dq[0] <= cutoff:
                dq.popleft()

            if len(dq) >= max_requests:
                retry_after = max(1, int(dq[0] + window_seconds - now))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many requests. Please wait a moment and try again.",
                    headers={"Retry-After": str(retry_after)},
                )
            dq.append(now)

    return _limiter
