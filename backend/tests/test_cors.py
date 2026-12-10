"""CORS tests against the real FastAPI application and middleware stack.

The frontend reads ``Retry-After`` from a cross-origin response. That header is
not CORS-safelisted, so the browser can only expose it when the server sends
``Access-Control-Expose-Headers``. These tests exercise the actual configured
middleware rather than a mocked ``Response`` object.
"""

from __future__ import annotations

import httpx
from sqlalchemy.exc import OperationalError

from core import settings
from db import get_db
from server import app as server_app
from tests.support import FakeDB


class ExplodingDB(FakeDB):
    async def execute(self, statement, params=None):
        raise OperationalError("SELECT", {}, ConnectionResetError("connection lost"))


def _exposed_headers(response: httpx.Response) -> set[str]:
    value = response.headers.get("access-control-expose-headers", "")
    return {item.strip().lower() for item in value.split(",") if item.strip()}


async def test_allowed_origin_preflight_keeps_credentials_and_origin():
    origin = settings.CORS_ORIGINS[0]
    transport = httpx.ASGITransport(app=server_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.options(
            "/api/v1/documents/",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"


async def test_allowed_origin_can_read_retry_after_on_database_503():
    origin = settings.CORS_ORIGINS[0]

    async def exploding_db():
        yield ExplodingDB()

    server_app.dependency_overrides[get_db] = exploding_db
    try:
        transport = httpx.ASGITransport(app=server_app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
        ) as client:
            client.cookies.set("memora_session", "any-session-token")
            response = await client.get(
                "/api/v1/documents/",
                headers={"Origin": origin},
            )
    finally:
        server_app.dependency_overrides.pop(get_db, None)

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"
    assert "retry-after" in _exposed_headers(response)


async def test_unauthorized_origin_is_not_allowed():
    transport = httpx.ASGITransport(app=server_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        simple = await client.get(
            "/",
            headers={"Origin": "http://evil.example"},
        )
        preflight = await client.options(
            "/api/v1/documents/",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "GET",
            },
        )

    assert "access-control-allow-origin" not in simple.headers
    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers


async def test_existing_allowed_origin_still_works():
    origin = settings.CORS_ORIGINS[0]
    transport = httpx.ASGITransport(app=server_app)

    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/", headers={"Origin": origin})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin
    assert response.headers["access-control-allow-credentials"] == "true"
