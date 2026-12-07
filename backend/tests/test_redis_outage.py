from __future__ import annotations

import pytest
from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from limits.errors import StorageError
from redis.exceptions import RedisError

from core._limiter import _email_limiter, check_email_rate_limit
from server import _rate_limit_storage_unavailable_handler


def test_rate_limit_storage_unavailable_handler_storage_error():
    """StorageError is turned into a 503 with Retry-After."""
    app = FastAPI()

    @app.get("/test")
    async def test_endpoint() -> dict[str, str]:
        return {"ok": "yes"}

    # Simulate a request that triggers the handler by raising StorageError
    # We can add an exception handler directly to the app, but easier is to call
    # the handler with a request and a StorageError instance.
    request = Request(scope={"type": "http", "method": "GET", "path": "/test"})
    exc = StorageError("mock storage failure")

    response = _rate_limit_storage_unavailable_handler(request, exc)
    assert isinstance(response, JSONResponse)
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers.get("Retry-After") == "5"
    assert (
        response.body
        == b'{"detail":"Rate limiting is temporarily unavailable. Please try again shortly."}'
    )


def test_rate_limit_storage_unavailable_handler_redis_error():
    """RedisError is also turned into a 503 with Retry-After."""
    request = Request(scope={"type": "http", "method": "GET", "path": "/test"})
    exc = RedisError("mock redis failure")

    response = _rate_limit_storage_unavailable_handler(request, exc)
    assert isinstance(response, JSONResponse)
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_check_email_rate_limit_storage_error():
    """check_email_rate_limit converts StorageError to HTTPException 503."""
    from unittest.mock import AsyncMock, patch

    # Mock the _email_limiter.hit to raise StorageError
    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.side_effect = StorageError("Storage unavailable")

        from fastapi import HTTPException

        with pytest.raises(HTTPException) as raised:
            await check_email_rate_limit("test@example.com")

        assert raised.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert raised.value.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_check_email_rate_limit_redis_error():
    """check_email_rate_limit converts RedisError to HTTPException 503."""
    from unittest.mock import AsyncMock, patch

    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.side_effect = RedisError("Redis down")

        from fastapi import HTTPException

        with pytest.raises(HTTPException) as raised:
            await check_email_rate_limit("test@example.com")

        assert raised.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert raised.value.headers.get("Retry-After") == "5"


def test_check_email_rate_limit_normal_flow():
    """check_email_rate_limit allows request when rate limit not exceeded."""
    from unittest.mock import AsyncMock, patch

    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.return_value = True  # allowed

        import asyncio

        # Should not raise
        asyncio.run(check_email_rate_limit("test@example.com"))
        mock_hit.assert_called_once()


def test_check_email_rate_limit_rate_limit_exceeded():
    """check_email_rate_limit raises 429 when limit is exceeded."""
    from unittest.mock import AsyncMock, patch

    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.return_value = False  # rate limited

        import asyncio

        from fastapi import HTTPException

        with pytest.raises(HTTPException) as raised:
            asyncio.run(check_email_rate_limit("test@example.com"))

        assert raised.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Too many requests" in raised.value.detail
