from __future__ import annotations

from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from limits.errors import StorageError
from redis.exceptions import RedisError

from core._limiter import _email_limiter, check_email_rate_limit
from server import _rate_limit_storage_unavailable_handler


def _request() -> Request:
    return Request(
        scope={
            "type": "http",
            "method": "GET",
            "path": "/test",
            "scheme": "http",
            "server": ("testserver", 80),
            "headers": [],
            "query_string": b"",
            "root_path": "",
            "http_version": "1.1",
        }
    )


@pytest.mark.asyncio
async def test_rate_limit_storage_unavailable_handler_storage_error():
    """StorageError is turned into a 503 with Retry-After."""
    request = _request()
    exc = StorageError("mock storage failure")

    response = await _rate_limit_storage_unavailable_handler(request, exc)

    assert isinstance(response, JSONResponse)
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers.get("Retry-After") == "5"
    assert (
        response.body
        == b'{"detail":"Rate limiting is temporarily unavailable. Please try again shortly."}'
    )


@pytest.mark.asyncio
async def test_rate_limit_storage_unavailable_handler_redis_error():
    """RedisError is also turned into a 503 with Retry-After."""
    request = _request()
    exc = RedisError("mock redis failure")

    response = await _rate_limit_storage_unavailable_handler(request, exc)

    assert isinstance(response, JSONResponse)
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_storage_error_handler_is_used_by_the_app():
    """The registered handler actually runs for a raised StorageError."""
    app = FastAPI()
    app.add_exception_handler(StorageError, _rate_limit_storage_unavailable_handler)

    @app.get("/boom")
    async def boom() -> None:
        raise StorageError("storage unavailable")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_check_email_rate_limit_storage_error():
    """check_email_rate_limit converts StorageError to HTTPException 503."""
    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.side_effect = StorageError("Storage unavailable")

        with pytest.raises(HTTPException) as raised:
            await check_email_rate_limit("test@example.com")

        assert raised.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert raised.value.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_check_email_rate_limit_redis_error():
    """check_email_rate_limit converts RedisError to HTTPException 503."""
    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.side_effect = RedisError("Redis down")

        with pytest.raises(HTTPException) as raised:
            await check_email_rate_limit("test@example.com")

        assert raised.value.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
        assert raised.value.headers.get("Retry-After") == "5"


@pytest.mark.asyncio
async def test_check_email_rate_limit_normal_flow():
    """check_email_rate_limit allows a request when the limit is not exceeded."""
    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.return_value = True

        await check_email_rate_limit("test@example.com")

        mock_hit.assert_awaited_once()


@pytest.mark.asyncio
async def test_check_email_rate_limit_rate_limit_exceeded():
    """check_email_rate_limit raises 429 when the limit is exceeded."""
    with patch.object(_email_limiter, "hit", new_callable=AsyncMock) as mock_hit:
        mock_hit.return_value = False

        with pytest.raises(HTTPException) as raised:
            await check_email_rate_limit("test@example.com")

        assert raised.value.status_code == status.HTTP_429_TOO_MANY_REQUESTS
        assert "Too many requests" in raised.value.detail
