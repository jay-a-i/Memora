"""Pure-ASGI JSON body guard and the chat messages cap.

Non-multipart request bodies are bounded by ``MAX_JSON_BODY_BYTES`` before
FastAPI parses them (413 by Content-Length and by streamed byte count);
uploads keep their own guard. ``ChatStreamRequestSchema.messages`` is capped
at ``CHAT_MAX_MESSAGES`` so an over-long list is a 422, not a memory bill.
"""

from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi import FastAPI

from core import settings
from core.security import UPLOAD_PATH, JsonBodyGuardMiddleware
from schemas import ChatRequestSchema, MessageRole
from schemas.chat_schemas import ChatMessageInputSchema
from tests.test_upload_guard import BodyReader, _invoke, _json_body, _scope

CAP = 100


@pytest.fixture(autouse=True)
def small_cap(monkeypatch):
    monkeypatch.setattr(settings, "MAX_JSON_BODY_BYTES", CAP, raising=False)


def _json_scope(path: str = "/api/v1/chat/stream", *, extra=()):
    merged = [(b"content-type", b"application/json"), *extra]
    return _scope(method="POST", path=path, headers=merged)


async def test_oversized_content_length_is_rejected_without_reading_the_body():
    reader = BodyReader()
    middleware = JsonBodyGuardMiddleware(reader)
    scope = _json_scope(extra=[(b"content-length", str(CAP + 1).encode())])

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"x" * 10, "more_body": False}],
    )

    assert sent[0]["status"] == 413
    assert "exceeds" in _json_body(sent)["detail"]
    assert reader.read_calls == 0


async def test_oversized_chunked_body_is_counted_and_aborted():
    reader = BodyReader()
    middleware = JsonBodyGuardMiddleware(reader)
    scope = _json_scope(extra=[(b"transfer-encoding", b"chunked")])
    chunks = [b"x" * 60, b"y" * 60]

    sent = await _invoke(
        middleware,
        scope,
        [
            {"type": "http.request", "body": chunks[0], "more_body": True},
            {"type": "http.request", "body": chunks[1], "more_body": False},
        ],
    )

    assert sent[0]["status"] == 413
    assert reader.response_started is False


async def test_body_just_under_the_limit_passes():
    reader = BodyReader()
    middleware = JsonBodyGuardMiddleware(reader)
    scope = _json_scope(extra=[(b"content-length", str(CAP).encode())])

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"x" * CAP, "more_body": False}],
    )

    assert sent[0]["status"] == 200
    assert bytes(reader.body) == b"x" * CAP


async def test_requests_without_a_body_pass_through():
    reader = BodyReader()
    middleware = JsonBodyGuardMiddleware(reader)
    scope = _scope(method="GET", path="/api/v1/documents/", headers=[])

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"", "more_body": False}],
    )

    assert sent[0]["status"] == 200
    assert reader.read_calls == 1


async def test_multipart_requests_are_left_to_the_upload_guard():
    reader = BodyReader()
    middleware = JsonBodyGuardMiddleware(reader)
    scope = _scope(
        method="POST",
        path="/api/v1/chat/stream",
        headers=[
            (b"content-type", b"multipart/form-data; boundary=abc"),
            (b"content-length", str(CAP + 1).encode()),
        ],
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"x" * 10, "more_body": False}],
    )

    assert sent[0]["status"] == 200


async def test_the_upload_path_is_not_double_guarded():
    reader = BodyReader()
    middleware = JsonBodyGuardMiddleware(reader)
    scope = _scope(
        method="POST",
        path=UPLOAD_PATH,
        headers=[
            (b"content-type", b"application/json"),
            (b"content-length", str(CAP + 1).encode()),
        ],
    )

    sent = await _invoke(
        middleware,
        scope,
        [{"type": "http.request", "body": b"x" * 10, "more_body": False}],
    )

    assert sent[0]["status"] == 200


def _messages(count: int) -> list[ChatMessageInputSchema]:
    return [
        ChatMessageInputSchema(role=MessageRole.USER, content=f"m{i}")
        for i in range(count)
    ]


async def test_messages_over_the_cap_return_422():
    app = FastAPI()

    @app.post("/chat/stream")
    async def stream(payload: ChatRequestSchema):
        return {"ok": True}

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        at_cap = await client.post(
            "/chat/stream",
            json={
                "session_id": str(uuid.uuid4()),
                "turn_id": "t1",
                "messages": [
                    {"role": "user", "content": f"m{i}"}
                    for i in range(settings.CHAT_MAX_MESSAGES)
                ],
            },
        )
        over_cap = await client.post(
            "/chat/stream",
            json={
                "session_id": str(uuid.uuid4()),
                "turn_id": "t2",
                "messages": [
                    {"role": "user", "content": f"m{i}"}
                    for i in range(settings.CHAT_MAX_MESSAGES + 1)
                ],
            },
        )

    assert at_cap.status_code == 200
    assert over_cap.status_code == 422
