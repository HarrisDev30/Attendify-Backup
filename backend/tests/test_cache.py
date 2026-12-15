from __future__ import annotations

import os
import sys

import pytest

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services import cache


@pytest.mark.asyncio
async def test_memory_cache_set_get_and_delete():
    await cache.close_cache()

    await cache.cache_set("test:item", {"ok": True, "count": 3}, ttl_seconds=60)
    assert await cache.cache_get("test:item") == {"ok": True, "count": 3}

    await cache.cache_delete("test:item")
    assert await cache.cache_get("test:item") is None


@pytest.mark.asyncio
async def test_memory_cache_prefix_delete():
    await cache.close_cache()

    await cache.cache_set("institutions:list:True", [{"code": "cjc"}], ttl_seconds=60)
    await cache.cache_set("institutions:slug:cjc", {"code": "cjc"}, ttl_seconds=60)
    await cache.cache_set("public:system_status", {"maintenance_mode": False}, ttl_seconds=60)

    await cache.cache_delete_prefix("institutions:")

    assert await cache.cache_get("institutions:list:True") is None
    assert await cache.cache_get("institutions:slug:cjc") is None
    assert await cache.cache_get("public:system_status") == {"maintenance_mode": False}

    await cache.close_cache()
