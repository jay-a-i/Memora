"""Webhook path exemptions: origin check skipped for exactly one path, body guard kept."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from core import settings
from core.security import (
    RAZORPAY_WEBHOOK_PATH,
    JsonBodyGuardMiddleware,
    TrustedOriginMiddleware,
)


def _app() -> TestClient:
    app = FastAPI()
    app.add_middleware(JsonBodyGuardMiddleware)
    app.add_middleware(TrustedOriginMiddleware)

    @app.post(RAZORPAY_WEBHOOK_PATH)
    def webhook() -> dict[str, str]:
        return {"ok": "yes"}

    @app.post("/api/v1/billing/checkout")
    def checkout() -> dict[str, str]:
        return {"ok": "yes"}

    return TestClient(app)


def test_only_the_exact_webhook_path_skips_the_origin_check():
    client = _app()
    hostile = {
        "origin": "https://evil.example",
        "sec-fetch-site": "cross-site",
    }

    allowed = client.post(RAZORPAY_WEBHOOK_PATH, headers=hostile, json={})
    assert allowed.status_code == 200

    blocked = client.post("/api/v1/billing/checkout", headers=hostile, json={})
    assert blocked.status_code == 403

    near_miss = client.post(
        RAZORPAY_WEBHOOK_PATH + "/extra", headers=hostile, json={}
    )
    assert near_miss.status_code == 403
    trailing = client.post(RAZORPAY_WEBHOOK_PATH + "/", headers=hostile, json={})
    assert trailing.status_code == 403


def test_json_body_guard_still_bounds_the_webhook_body(monkeypatch):
    monkeypatch.setattr(settings, "MAX_JSON_BODY_BYTES", 64, raising=False)
    client = _app()

    response = client.post(
        RAZORPAY_WEBHOOK_PATH,
        content=b"x" * 100,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 413
