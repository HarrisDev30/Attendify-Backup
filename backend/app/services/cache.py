"""Hybrid async TTL cache (Redis when REDIS_URL is set, in-memory fallback otherwise)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from app.config import settings

logger = logging.getLogger(__name__)

_MAX_MEMORY_ENTRIES = 512
_memory_cache: dict[str, tuple[float, Any]] = {}
_memory_lock = asyncio.Lock()

_redis_client: Any = None
_redis_retry_after: float = 0.0
_REDIS_RETRY_COOLDOWN_SECONDS = 60.0


async def _get_redis() -> Any | None:
    """Lazily initialize an async Redis client if settings.redis_url is configured."""
    global _redis_client, _redis_retry_after

    if not settings.redis_url:
        return None
    if _redis_client is not None:
        return _redis_client

    now = time.monotonic()
    if now < _redis_retry_after:
        return None

    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=1.5,
            socket_timeout=1.5,
        )
        await client.ping()
        _redis_client = client
        _redis_retry_after = 0.0
        logger.info("Redis cache connected.")
    except Exception as exc:
        _redis_retry_after = now + _REDIS_RETRY_COOLDOWN_SECONDS
        logger.warning("Redis unavailable (%s); falling back to in-memory TTL cache.", exc)
        _redis_client = None
    return _redis_client


def _prune_memory_cache(now: float) -> None:
    expired = [k for k, (expires_at, _) in _memory_cache.items() if expires_at <= now]
    for k in expired:
        _memory_cache.pop(k, None)

    while len(_memory_cache) >= _MAX_MEMORY_ENTRIES:
        oldest_key = next(iter(_memory_cache))
        _memory_cache.pop(oldest_key, None)


async def cache_get(key: str) -> Any | None:
    """Fetch a cached JSON-serializable value by key, or None if missing/expired."""
    redis_client = await _get_redis()
    if redis_client is not None:
        try:
            raw = await redis_client.get(key)
            if raw is not None:
                return json.loads(raw)
        except Exception as exc:
            logger.debug("Redis get failed for %s: %s", key, exc)

    now = time.monotonic()
    async with _memory_lock:
        entry = _memory_cache.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if expires_at <= now:
            _memory_cache.pop(key, None)
            return None
        return value


async def cache_set(key: str, value: Any, ttl_seconds: int = 60) -> None:
    """Store a JSON-serializable value under key for ttl_seconds."""
    if ttl_seconds <= 0:
        return

    redis_client = await _get_redis()
    if redis_client is not None:
        try:
            await redis_client.setex(key, ttl_seconds, json.dumps(value, default=str))
            return
        except Exception as exc:
            logger.debug("Redis set failed for %s: %s", key, exc)

    now = time.monotonic()
    async with _memory_lock:
        _prune_memory_cache(now)
        _memory_cache[key] = (now + ttl_seconds, value)


async def cache_delete(*keys: str) -> None:
    """Remove one or more exact keys from cache."""
    if not keys:
        return

    redis_client = await _get_redis()
    if redis_client is not None:
        try:
            await redis_client.delete(*keys)
        except Exception as exc:
            logger.debug("Redis delete failed: %s", exc)

    async with _memory_lock:
        for k in keys:
            _memory_cache.pop(k, None)


async def cache_delete_prefix(prefix: str) -> None:
    """Remove all cached keys matching the given prefix."""
    redis_client = await _get_redis()
    if redis_client is not None:
        try:
            matched = [k async for k in redis_client.scan_iter(match=f"{prefix}*")]
            if matched:
                await redis_client.delete(*matched)
        except Exception as exc:
            logger.debug("Redis prefix delete failed for %s: %s", prefix, exc)

    async with _memory_lock:
        for k in [k for k in _memory_cache if k.startswith(prefix)]:
            _memory_cache.pop(k, None)


async def close_cache() -> None:
    """Close Redis connection (if active) and clear in-memory cache on shutdown."""
    global _redis_client, _redis_retry_after

    if _redis_client is not None:
        try:
            await _redis_client.aclose()
        except Exception:
            pass
        _redis_client = None
    _redis_retry_after = 0.0

    async with _memory_lock:
        _memory_cache.clear()
