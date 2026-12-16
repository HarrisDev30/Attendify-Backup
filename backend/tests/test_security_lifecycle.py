from __future__ import annotations

import os
import sys
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request

_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.middleware.auth import get_optional_user
from app.middleware.rate_limit import _buckets, rate_limit
from app.services.auth_service import create_access_token


def _fake_request(ip: str = "127.0.0.1", headers: list[tuple[bytes, bytes]] | None = None) -> Request:
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": headers or [],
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


@pytest.mark.asyncio
async def test_rate_limiter_prefers_cf_connecting_ip():
    _buckets.clear()
    limiter = rate_limit(max_requests=1, window_seconds=60, key_prefix="test_cf")

    req_a = _fake_request(
        "127.0.0.1",
        headers=[
            (b"x-forwarded-for", b"127.0.0.1"),
            (b"cf-connecting-ip", b"203.0.113.10"),
        ],
    )
    req_b = _fake_request(
        "127.0.0.1",
        headers=[
            (b"x-forwarded-for", b"127.0.0.1"),
            (b"cf-connecting-ip", b"203.0.113.11"),
        ],
    )

    await limiter(req_a)
    with pytest.raises(HTTPException) as exc:
        await limiter(req_a)
    assert exc.value.status_code == 429

    # Different CF-Connecting-IP behind same local tunnel proxy is unaffected
    await limiter(req_b)
    _buckets.clear()


@pytest.mark.asyncio
async def test_get_optional_user_enforces_token_version_and_is_active():
    uid = uuid.uuid4()
    active_user = SimpleNamespace(id=uid, is_active=True, token_version=2)
    inactive_user = SimpleNamespace(id=uid, is_active=False, token_version=2)

    db_active = AsyncMock()
    db_active.get.return_value = active_user

    # Missing tv claim is rejected
    legacy_token = create_access_token({"sub": str(uid)})
    assert await get_optional_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=legacy_token), db_active) is None

    # Stale tv claim is rejected
    stale_token = create_access_token({"sub": str(uid), "tv": 1})
    assert await get_optional_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=stale_token), db_active) is None

    # Matching tv claim on active user succeeds
    valid_token = create_access_token({"sub": str(uid), "tv": 2})
    assert await get_optional_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=valid_token), db_active) is active_user

    # Matching tv claim on inactive user is rejected
    db_inactive = AsyncMock()
    db_inactive.get.return_value = inactive_user
    assert await get_optional_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=valid_token), db_inactive) is None


@pytest.mark.asyncio
async def test_request_data_removal_deletes_embeddings_and_rebuilds_faiss(monkeypatch):
    from unittest.mock import MagicMock
    from fastapi import BackgroundTasks
    from app.api import attendees as attendees_api
    from app.schemas.attendee import DataRemovalRequestBody

    inst_id = uuid.uuid4()
    att_id = uuid.uuid4()
    user_id = uuid.uuid4()
    attendee = SimpleNamespace(
        id=att_id,
        institution_id=inst_id,
        consent_given=True,
        consent_given_at="2026-01-01T00:00:00Z",
    )
    user = SimpleNamespace(id=user_id, email="student@example.com")

    monkeypatch.setattr(attendees_api, "_get_attendee_for_user", AsyncMock(return_value=attendee))
    audit_mock = AsyncMock()
    monkeypatch.setattr(attendees_api.audit_service, "log_action", audit_mock)

    added_objects = []
    session = AsyncMock()
    session.add = MagicMock(side_effect=lambda obj: added_objects.append(obj))

    async def fake_refresh(obj):
        obj.id = uuid.uuid4()

    session.refresh = AsyncMock(side_effect=fake_refresh)

    bg = BackgroundTasks()
    res = await attendees_api.request_data_removal(
        body=DataRemovalRequestBody(reason="Testing removal"),
        background_tasks=bg,
        session=session,
        current_user=user,
    )

    assert res.success is True
    assert attendee.consent_given is False
    assert attendee.consent_given_at is None
    assert session.execute.await_count == 1
    assert len(added_objects) == 1
    assert added_objects[0].status == "completed"
    assert added_objects[0].completed_date is not None
    assert any(task.func is attendees_api.force_rebuild and task.args == (inst_id,) for task in bg.tasks)
    audit_mock.assert_awaited_once()
