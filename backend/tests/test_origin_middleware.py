"""Tests for TrustedOriginMiddleware in backend/core/security.py."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import settings
from core.security import TrustedOriginMiddleware


def test_safe_methods_pass():
    """GET, HEAD, OPTIONS, TRACE are never blocked."""
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.get("/")
    def read_root() -> dict[str, str]:
        return {"ok": "yes"}

    client = TestClient(app)
    # GET without any origin header passes
    resp = client.get("/")
    assert resp.status_code == 200
    # OPTIONS passes (preflight)
    resp = client.options("/")
    assert resp.status_code == 405  # FastAPI returns 405 by default because there's no route
    # HEAD also passes
    resp = client.head("/")
    assert resp.status_code == 405


def test_unsafe_post_with_matching_origin():
    """POST with an origin in CORS_ORIGINS passes."""
    original = settings.CORS_ORIGINS
    try:
        settings.CORS_ORIGINS = ["http://localhost:3000"]
        app = FastAPI()
        app.add_middleware(TrustedOriginMiddleware)

        @app.post("/")
        def post_foo() -> dict[str, str]:
            return {"created": "yes"}

        client = TestClient(app)
        resp = client.post("/", headers={"origin": "http://localhost:3000"})
        assert resp.status_code == 200
    finally:
        settings.CORS_ORIGINS = original


def test_unsafe_post_with_non_matching_origin_rejected():
    """POST with an origin not in CORS_ORIGINS is 403."""
    original = settings.CORS_ORIGINS
    try:
        settings.CORS_ORIGINS = ["http://localhost:3000"]
        app = FastAPI()
        app.add_middleware(TrustedOriginMiddleware)

        @app.post("/")
        def post_foo() -> dict[str, str]:
            return {"created": "yes"}

        client = TestClient(app)
        resp = client.post("/", headers={"origin": "https://evil.com"})
        assert resp.status_code == 403
        assert resp.json() == {"detail": "Request origin is not allowed."}
    finally:
        settings.CORS_ORIGINS = original


def test_unsafe_post_without_origin_but_with_sec_fetch_site_same_origin_allowed():
    """POST with no Origin but Sec-Fetch-Site=same-origin passes."""
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.post("/")
    def post_foo() -> dict[str, str]:
        return {"created": "yes"}

    client = TestClient(app)
    resp = client.post("/", headers={"sec-fetch-site": "same-origin"})
    assert resp.status_code == 200


def test_unsafe_post_without_origin_and_sec_fetch_site_none_allowed():
    """POST with no Origin and Sec-Fetch-Site=none passes (non-browser client)."""
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.post("/")
    def post_foo() -> dict[str, str]:
        return {"created": "yes"}

    client = TestClient(app)
    resp = client.post("/", headers={"sec-fetch-site": "none"})
    assert resp.status_code == 200


def test_unsafe_post_without_origin_and_without_sec_fetch_site_allowed():
    """POST with neither header is allowed for non-browser clients.

    Modern browsers send Origin on unsafe cross-site requests, so a request
    with neither header cannot be a browser-driven CSRF request. Requiring a
    header here would break curl and server-to-server clients without adding
    protection.
    """
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.post("/")
    def post_foo() -> dict[str, str]:
        return {"created": "yes"}

    client = TestClient(app)
    resp = client.post("/")  # No headers
    assert resp.status_code == 200


def test_allowed_origin_with_contradictory_cross_site_fetch_site_is_rejected():
    """An allowed Origin cannot legitimately be paired with cross-site."""
    original = settings.CORS_ORIGINS
    try:
        settings.CORS_ORIGINS = ["http://localhost:3000"]
        app = FastAPI()
        app.add_middleware(TrustedOriginMiddleware)

        @app.post("/")
        def post_foo() -> dict[str, str]:
            return {"created": "yes"}

        client = TestClient(app)
        resp = client.post(
            "/",
            headers={
                "origin": "http://localhost:3000",
                "sec-fetch-site": "cross-site",
            },
        )
        assert resp.status_code == 403
    finally:
        settings.CORS_ORIGINS = original


def test_same_site_fetch_site_is_rejected_without_an_allowed_origin():
    """A sibling subdomain is not automatically trusted."""
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.post("/")
    def post_foo() -> dict[str, str]:
        return {"created": "yes"}

    client = TestClient(app)
    resp = client.post("/", headers={"sec-fetch-site": "same-site"})
    assert resp.status_code == 403


def test_unsafe_post_with_untrusted_sec_fetch_site_rejected():
    """POST with Sec-Fetch-Site=external is rejected."""
    app = FastAPI()
    app.add_middleware(TrustedOriginMiddleware)

    @app.post("/")
    def post_foo() -> dict[str, str]:
        return {"created": "yes"}

    client = TestClient(app)
    resp = client.post("/", headers={"sec-fetch-site": "external"})
    assert resp.status_code == 403
    assert resp.json() == {"detail": "Request origin is not allowed."}


def test_options_preflight_unconditionally_allowed():
    """OPTIONS method is never blocked, regardless of origin headers."""
    original = settings.CORS_ORIGINS
    try:
        settings.CORS_ORIGINS = []
        app = FastAPI()
        app.add_middleware(TrustedOriginMiddleware)

        @app.options("/")
        def options_foo() -> dict[str, str]:
            return {"ok": "yes"}

        client = TestClient(app)
        # OPTIONS with mismatched origin should still succeed
        resp = client.options("/", headers={"origin": "http://evil.com"})
        # FastAPI will respond 200 because we have an options route
        assert resp.status_code == 200
        # OPTIONS with Sec-Fetch-Site=external should also succeed
        resp = client.options("/", headers={"sec-fetch-site": "external"})
        assert resp.status_code == 200
    finally:
        settings.CORS_ORIGINS = original


def test_unsafe_method_with_trailing_slash_normalised():
    """Origin with trailing slash should match CORS_ORIGINS after stripping."""
    original = settings.CORS_ORIGINS
    try:
        settings.CORS_ORIGINS = ["http://localhost:3000"]
        app = FastAPI()
        app.add_middleware(TrustedOriginMiddleware)

        @app.post("/")
        def post_foo() -> dict[str, str]:
            return {"created": "yes"}

        client = TestClient(app)
        # Origin includes trailing slash; should be stripped and match
        resp = client.post("/", headers={"origin": "http://localhost:3000/"})
        assert resp.status_code == 200
        # Origin missing slash also matches
        resp = client.post("/", headers={"origin": "http://localhost:3000"})
        assert resp.status_code == 200
    finally:
        settings.CORS_ORIGINS = original
