from __future__ import annotations

import os
import sys

import pytest
from fastapi import HTTPException
from starlette.requests import Request

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.middleware.rate_limit import _buckets, rate_limit


def _fake_request(ip: str = "127.0.0.1") -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": [],
            "client": (ip, 12345),
        }
    )


@pytest.mark.asyncio
async def test_rate_limiter_blocks_excess_requests():
    _buckets.clear()
    limiter = rate_limit(max_requests=2, window_seconds=60, key_prefix="test_login")
    req = _fake_request("10.0.0.5")

    await limiter(req)
    await limiter(req)
    with pytest.raises(HTTPException) as exc:
        await limiter(req)
    assert exc.value.status_code == 429

    # Different IP is unaffected
    await limiter(_fake_request("10.0.0.6"))
    _buckets.clear()
