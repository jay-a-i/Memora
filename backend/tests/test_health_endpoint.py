"""GET /api/v1/health — the deployment health contract.

200 {"status": "ok"} only when both PostgreSQL and Redis answer; 503
otherwise. No auth, versions or driver detail in the body.
"""

from __future__ import annotations

import httpx
import pytest

from api.v1.endpoints import health as health_endpoints
from server import app as server_app


async def _get(monkeypatch, *, db_ok: bool, redis_ok: bool) -> httpx.Response:
    async def fake_db_health(_session=None):
        return (
            {"status": "healthy", "database": "connected"}
            if db_ok
            else {"status": "unhealthy", "database": "disconnected"}
        )

    async def fake_redis() -> bool:
        return redis_ok

    monkeypatch.setattr(health_endpoints, "check_db_health", fake_db_health)
    monkeypatch.setattr(health_endpoints, "_check_redis", fake_redis)

    transport = httpx.ASGITransport(app=server_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        return await client.get("/api/v1/health")


async def test_health_is_ok_when_database_and_redis_answer(monkeypatch):
    response = await _get(monkeypatch, db_ok=True, redis_ok=True)
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    ("db_ok", "redis_ok"),
    [(False, True), (True, False), (False, False)],
)
async def test_health_is_503_when_a_dependency_is_down(monkeypatch, db_ok, redis_ok):
    response = await _get(monkeypatch, db_ok=db_ok, redis_ok=redis_ok)
    assert response.status_code == 503
    assert response.json() == {"status": "error"}
