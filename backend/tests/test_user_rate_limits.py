"""Per-user rate limits and pre-persist document quotas."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from fastapi import BackgroundTasks, HTTPException
from limits.errors import StorageError
from limits.util import WindowStats
from redis.exceptions import RedisError

from api.v1.dependencies import enforce_chat_rate_limit, enforce_upload_rate_limit
from api.v1.endpoints.documents import upload_document
from core import settings
from core._limiter import (
    _upload_ip_limiter,
    _user_limiter,
    check_upload_ip_rate_limit,
    check_user_rate_limit,
)
from tests.support import FakeDB, FakeResult, make_user


class CountDB(FakeDB):
    """Returns one count per product query, in execution order."""

    def __init__(self, counts: list[int]) -> None:
        self.counts = list(counts)
        super().__init__(self._route)

    def _route(self, statement) -> FakeResult:
        if "count" in str(statement).lower():
            return FakeResult([self.counts.pop(0)])
        return FakeResult()


class Upload:
    def __init__(self, filename: str = "report.txt") -> None:
        self.filename = filename
        self.read_calls = 0

    async def read(self, size: int) -> bytes:
        self.read_calls += 1
        return b""

    async def close(self) -> None:
        return None


async def _call_upload(db, file=None):
    return await upload_document(
        background_tasks=BackgroundTasks(),
        file=file or Upload(),
        current_user=make_user(),
        db=db,
    )


async def test_user_limit_allows_when_under_the_limit():
    with patch.object(_user_limiter, "hit", new_callable=AsyncMock) as hit:
        hit.return_value = True
        await check_user_rate_limit("user-1", "20/minute", "chat-minute")


async def test_user_limit_returns_429_with_remaining_window_time():
    with (
        patch.object(_user_limiter, "hit", new_callable=AsyncMock) as hit,
        patch.object(
            _user_limiter, "get_window_stats", new_callable=AsyncMock
        ) as stats,
        patch("core._limiter.time.time", return_value=1_000.0),
    ):
        hit.return_value = False
        stats.return_value = WindowStats(reset_time=1_042.0, remaining=0)
        with pytest.raises(HTTPException) as raised:
            await check_user_rate_limit("user-1", "20/minute", "chat-minute")

    assert raised.value.status_code == 429
    assert raised.value.headers["Retry-After"] == "42"
    stats.assert_awaited_once()


async def test_user_limit_falls_back_to_window_length_without_stats():
    with (
        patch.object(_user_limiter, "hit", new_callable=AsyncMock) as hit,
        patch.object(
            _user_limiter, "get_window_stats", new_callable=AsyncMock
        ) as stats,
    ):
        hit.return_value = False
        stats.side_effect = NotImplementedError
        with pytest.raises(HTTPException) as raised:
            await check_user_rate_limit("user-1", "20/minute", "chat-minute")

    assert raised.value.status_code == 429
    assert raised.value.headers["Retry-After"] == "60"


@pytest.mark.parametrize("error", [StorageError("down"), RedisError("down")])
async def test_user_limit_fails_closed_when_redis_is_down(error):
    with patch.object(_user_limiter, "hit", new_callable=AsyncMock) as hit:
        hit.side_effect = error
        with pytest.raises(HTTPException) as raised:
            await check_user_rate_limit("user-1", "20/minute", "chat-minute")

    assert raised.value.status_code == 503
    assert raised.value.headers["Retry-After"] == "5"


async def test_stats_failure_still_fails_closed():
    with (
        patch.object(_user_limiter, "hit", new_callable=AsyncMock) as hit,
        patch.object(
            _user_limiter, "get_window_stats", new_callable=AsyncMock
        ) as stats,
    ):
        hit.return_value = False
        stats.side_effect = StorageError("down")
        with pytest.raises(HTTPException) as raised:
            await check_user_rate_limit("user-1", "20/minute", "chat-minute")

    assert raised.value.status_code == 503
    assert raised.value.headers["Retry-After"] == "5"


async def test_upload_ip_limit_is_per_ip_and_uses_the_configured_rate():
    keys: list[str] = []
    items = []

    async def hit(item, key):
        items.append(item)
        keys.append(key)
        return True

    with patch.object(_upload_ip_limiter, "hit", new=hit):
        await check_upload_ip_rate_limit("203.0.113.5")
        await check_upload_ip_rate_limit("203.0.113.6")

    assert keys == ["upload-ip:203.0.113.5", "upload-ip:203.0.113.6"]
    assert items[0].amount == settings.UPLOAD_IP_RATE_PER_MINUTE
    assert items[0].get_expiry() == 60


async def test_chat_dependency_checks_minute_and_day_windows():
    user = make_user()
    keys: list[str] = []

    async def hit(item, key):
        keys.append(key)
        return True

    with patch.object(_user_limiter, "hit", new=hit):
        returned = await enforce_chat_rate_limit(user)

    assert returned is user
    assert keys == [f"chat-minute:{user.id}", f"chat-day:{user.id}"]


async def test_upload_dependency_checks_the_hourly_window():
    user = make_user()
    keys: list[str] = []

    async def hit(item, key):
        keys.append(key)
        return True

    with patch.object(_user_limiter, "hit", new=hit):
        returned = await enforce_upload_rate_limit(user)

    assert returned is user
    assert keys == [f"upload-hour:{user.id}"]


async def test_user_limit_keys_are_per_user_not_global():
    keys: list[str] = []

    async def hit(item, key):
        keys.append(key)
        return True

    with patch.object(_user_limiter, "hit", new=hit):
        await check_user_rate_limit("user-a", "20/minute", "chat-minute")
        await check_user_rate_limit("user-b", "20/minute", "chat-minute")

    assert keys == ["chat-minute:user-a", "chat-minute:user-b"]


async def test_document_quota_is_rejected_before_the_file_is_read(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "MAX_DOCUMENTS_PER_USER", 1)
    db = CountDB([1])
    upload = Upload()

    with pytest.raises(HTTPException) as raised:
        await _call_upload(db, upload)

    assert raised.value.status_code == 409
    assert "document limit" in raised.value.detail.lower()
    assert upload.read_calls == 0
    assert list(tmp_path.iterdir()) == []


async def test_concurrent_ingestion_quota_is_rejected_before_the_file_is_read(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "MAX_CONCURRENT_INGESTIONS_PER_USER", 3)
    db = CountDB([0, 3])
    upload = Upload()

    with pytest.raises(HTTPException) as raised:
        await _call_upload(db, upload)

    assert raised.value.status_code == 409
    assert "already being processed" in raised.value.detail
    assert upload.read_calls == 0
    assert list(tmp_path.iterdir()) == []


async def test_quota_is_rechecked_under_an_advisory_lock_after_the_upload(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "MAX_DOCUMENTS_PER_USER", 2)
    # Preflight: 0 documents, 0 processing. Final check: 2 documents.
    db = CountDB([0, 0, 2, 0])
    upload = Upload()

    with pytest.raises(HTTPException) as raised:
        await _call_upload(db, upload)

    assert raised.value.status_code == 409
    assert "document limit" in raised.value.detail.lower()
    assert upload.read_calls > 0
    assert db.rollbacks >= 1
    assert db.added == []
    assert list(tmp_path.iterdir()) == []
    assert any(
        "pg_advisory_xact_lock" in str(statement).lower()
        for statement in db.statements
    )
