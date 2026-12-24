"""Two-subdomain production shape: app.<domain> calling api.<domain>.

The frontend is served from one subdomain (Cloudflare Workers static assets) and the API
from another (the VM), under one registrable domain so the HttpOnly
session cookie stays same-site. This pins exactly which backend settings
make that work — ``FRONTEND_URL``/``CORS_ORIGINS`` naming the app origin,
``COOKIE_SECURE=true`` — and the cookie attributes the login route really
sets (Secure, HttpOnly, SameSite=Lax, host-only: no Domain attribute, so
the cookie belongs to the API subdomain alone).
"""

from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware

from api.v1.dependencies._auth import _set_session_cookie
from core import settings
from core.security import TrustedOriginMiddleware

APP_ORIGIN = "https://app.example.com"
API_BASE = "https://api.example.com"


@pytest.fixture
def prod_app(monkeypatch):
    """Minimal app carrying the production middleware stack and cookie code."""
    monkeypatch.setattr(settings, "COOKIE_SECURE", True)
    monkeypatch.setattr(settings, "FRONTEND_URL", APP_ORIGIN)
    monkeypatch.setattr(settings, "CORS_ORIGINS", [APP_ORIGIN])

    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[APP_ORIGIN],
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "PATCH"],
        allow_headers=["Accept", "Content-Type", "X-Request-ID"],
        expose_headers=["Retry-After"],
    )

    @app.post("/api/v1/auth/login")
    async def login(response: Response):
        _set_session_cookie(response, "test-session-token")
        return {"ok": True}

    @app.get("/api/v1/auth/me")
    async def me():
        return {"ok": True}

    return app


async def _request(app, method: str, path: str, *, origin: str, **kwargs):
    headers = {"Origin": origin}
    headers.update(kwargs.pop("headers", {}))
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url=API_BASE, follow_redirects=False
    ) as client:
        return await client.request(method, path, headers=headers, **kwargs)


async def test_app_origin_preflight_is_allowed_with_credentials(prod_app):
    response = await _request(
        prod_app,
        "OPTIONS",
        "/api/v1/auth/login",
        origin=APP_ORIGIN,
        headers={
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == APP_ORIGIN
    assert response.headers["access-control-allow-credentials"] == "true"


async def test_login_from_app_origin_sets_a_secure_host_only_cookie(prod_app):
    response = await _request(
        prod_app, "POST", "/api/v1/auth/login", origin=APP_ORIGIN
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == APP_ORIGIN

    cookie = response.headers["set-cookie"]
    assert "memora_session=test-session-token" in cookie
    assert "Secure" in cookie
    assert "HttpOnly" in cookie
    assert "SameSite=lax" in cookie
    # Host-only for the API subdomain: no Domain attribute is set by design.
    assert "Domain=" not in cookie


@pytest.mark.parametrize(
    "origin",
    [
        "https://other.example.com",
        "https://example.com.evil.example",
        "http://app.example.com",
    ],
)
async def test_non_app_origins_are_not_allowed(prod_app, origin):
    preflight = await _request(
        prod_app,
        "OPTIONS",
        "/api/v1/auth/login",
        origin=origin,
        headers={
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )
    assert "access-control-allow-origin" not in preflight.headers

    # An unsafe actual request is rejected by TrustedOriginMiddleware
    # before it reaches CORS (safe methods are exempt by design).
    actual = await _request(prod_app, "POST", "/api/v1/auth/login", origin=origin)
    assert actual.status_code == 403
    assert "access-control-allow-origin" not in actual.headers
