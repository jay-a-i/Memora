"""Pure-ASGI upload guard: reject before FastAPI parses the multipart body."""

from __future__ import annotations

import json

import pytest
from fastapi import HTTPException

from core import settings
from core.security import (
    UPLOAD_PATH,
    UploadGuardMiddleware,
    _MULTIPART_OVERHEAD_ALLOWANCE,
)


@pytest.fixture(autouse=True)
def allow_upload_ip(monkeypatch):
    """The pre-body IP limit is exercised explicitly by the tests below."""

    async def allow(_client_ip: str) -> None:
        return None

    monkeypatch.setattr("core.security.check_upload_ip_rate_limit", allow)


def _scope(
    *,
    method: str = "POST",
    path: str = UPLOAD_PATH,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> dict:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 1234),
        "headers": headers or [],
    }


class BodyReader:
    """Downstream app that records whether the body was read."""

    def __init__(self) -> None:
        self.read_calls = 0
        self.body = bytearray()
        self.response_started = False

    async def __call__(self, scope, receive, send) -> None:
        while True:
            message = await receive()
            self.read_calls += 1
            if message["type"] == "http.request":
                self.body.extend(message.get("body", b""))
                if not message.get("more_body", False):
                    break
        self.response_started = True
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": b"{}"})


def _receive_messages(messages: list[dict]):
    queue = list(messages)

    async def receive() -> dict:
        if queue:
            return queue.pop(0)
        return {"type": "http.request", "body": b"", "more_body": False}

    return receive


async def _invoke(middleware, scope, messages):
    sent: list[dict] = []
    receive = _receive_messages(messages)

    async def send(message: dict) -> None:
        sent.append(message)

    await middleware(scope, receive, send)
    return sent


def _json_body(sent: list[dict]) -> dict:
    body = b"".join(
        message.get("body", b"")
        for message in sent
        if message["type"] == "http.response.body"
    )
    return json.loads(body)


async def test_missing_cookie_is_rejected_without_reading_the_body():
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    scope = _scope(headers=[(b"content-length", b"100")])

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"x" * 100, "more_body": False}],
    )

    assert sent[0]["status"] == 401
    assert _json_body(sent) == {"detail": "Not authenticated"}
    assert reader.read_calls == 0


async def test_oversized_content_length_is_rejected_without_reading_the_body():
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    cap = settings.MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_ALLOWANCE
    scope = _scope(
        headers=[
            (b"cookie", b"memora_session=abc"),
            (b"content-length", str(cap + 1).encode()),
        ]
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"x" * 10, "more_body": False}],
    )

    assert sent[0]["status"] == 413
    assert "exceeds" in _json_body(sent)["detail"]
    assert reader.read_calls == 0


async def test_ip_rate_limit_rejection_stops_the_body_before_it_is_read(monkeypatch):
    async def deny(_client_ip: str) -> None:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": "17"},
        )

    monkeypatch.setattr("core.security.check_upload_ip_rate_limit", deny)
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    scope = _scope(
        headers=[
            (b"cookie", b"memora_session=abc"),
            (b"content-length", b"10"),
        ]
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"0123456789", "more_body": False}],
    )

    assert sent[0]["status"] == 429
    assert dict(sent[0]["headers"])[b"retry-after"] == b"17"
    assert reader.read_calls == 0


async def test_ip_rate_limit_storage_failure_fails_closed_before_the_body(monkeypatch):
    async def unavailable(_client_ip: str) -> None:
        raise HTTPException(
            status_code=503,
            detail="Rate limiting is temporarily unavailable. Please try again shortly.",
            headers={"Retry-After": "5"},
        )

    monkeypatch.setattr("core.security.check_upload_ip_rate_limit", unavailable)
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    scope = _scope(
        headers=[
            (b"cookie", b"memora_session=abc"),
            (b"content-length", b"10"),
        ]
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"0123456789", "more_body": False}],
    )

    assert sent[0]["status"] == 503
    assert dict(sent[0]["headers"])[b"retry-after"] == b"5"
    assert reader.read_calls == 0


async def test_cheap_rejections_happen_before_the_ip_limiter(monkeypatch):
    seen: list[str] = []

    async def record(client_ip: str) -> None:
        seen.append(client_ip)

    monkeypatch.setattr("core.security.check_upload_ip_rate_limit", record)

    # Missing cookie: 401 without spending a Redis operation.
    middleware = UploadGuardMiddleware(BodyReader())
    sent = await _invoke(
        middleware,
        _scope(headers=[(b"content-length", b"10")]),
        [],
    )
    assert sent[0]["status"] == 401

    # Declared length over the cap: 413 without spending a Redis operation.
    cap = settings.MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_ALLOWANCE
    middleware = UploadGuardMiddleware(BodyReader())
    sent = await _invoke(
        middleware,
        _scope(
            headers=[
                (b"cookie", b"memora_session=abc"),
                (b"content-length", str(cap + 1).encode()),
            ]
        ),
        [],
    )
    assert sent[0]["status"] == 413
    assert seen == []


async def test_ip_limiter_uses_the_client_ip_and_runs_once(monkeypatch):
    seen: list[str] = []

    async def record(client_ip: str) -> None:
        seen.append(client_ip)

    monkeypatch.setattr("core.security.check_upload_ip_rate_limit", record)
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    scope = _scope(
        headers=[
            (b"cookie", b"memora_session=abc"),
            (b"content-length", b"10"),
        ]
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"0123456789", "more_body": False}],
    )

    assert sent[0]["status"] == 200
    assert seen == ["127.0.0.1"]


async def test_authenticated_request_within_the_cap_reaches_the_app():
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    scope = _scope(
        headers=[
            (b"cookie", b"memora_session=abc"),
            (b"content-length", b"10"),
        ]
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"0123456789", "more_body": False}],
    )

    assert sent[0]["status"] == 200
    assert reader.read_calls == 1
    assert bytes(reader.body) == b"0123456789"


async def test_chunked_body_without_content_length_is_counted_and_aborted():
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    cap = settings.MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_ALLOWANCE
    chunk = b"x" * 1024
    chunks = [chunk] * ((cap // len(chunk)) + 1)

    scope = _scope(headers=[(b"cookie", b"memora_session=abc")])
    sent = await _invoke(
        middleware,
        scope,
        [
            {
                "type": "http.request",
                "body": chunk,
                "more_body": index < len(chunks) - 1,
            }
            for index, chunk in enumerate(chunks)
        ],
    )

    assert sent[0]["status"] == 413
    assert "exceeds" in _json_body(sent)["detail"]
    assert reader.response_started is False


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", UPLOAD_PATH),
        ("POST", "/api/v1/documents/"),
        ("POST", "/api/v1/chat/stream"),
    ],
)
async def test_guard_only_applies_to_the_upload_route(
    method: str, path: str, monkeypatch
):
    async def unexpected(_client_ip: str) -> None:
        raise AssertionError("the upload IP limiter must not run for other routes")

    monkeypatch.setattr("core.security.check_upload_ip_rate_limit", unexpected)
    reader = BodyReader()
    middleware = UploadGuardMiddleware(reader)
    scope = _scope(method=method, path=path)

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"", "more_body": False}],
    )

    assert sent[0]["status"] == 200
    assert reader.read_calls == 1
