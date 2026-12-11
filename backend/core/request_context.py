"""Request-scoped logging context and middleware.

Every log line emitted while serving a request carries the same request id, so
one client request can be followed through the API, services and background
tasks. An inbound ``X-Request-ID`` is accepted only when it is short and made of
safe characters; otherwise a fresh id is generated and echoed back.
"""

from __future__ import annotations

import contextvars
import logging
import re
import uuid

REQUEST_ID_HEADER = "x-request-id"
_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9._~-]{1,128}")
_request_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "request_id", default="-"
)


def current_request_id() -> str:
    return _request_id.get()


def normalise_request_id(value: str | None) -> str:
    """Keep a sane caller value, otherwise generate an opaque id."""
    if value is not None:
        candidate = value.strip()
        if _SAFE_REQUEST_ID.fullmatch(candidate):
            return candidate
    return uuid.uuid4().hex


class RequestIDLogFilter(logging.Filter):
    """Adds ``request_id`` to every record handled by a configured handler."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id.get()
        return True


class RequestIDMiddleware:
    """Pure ASGI middleware so streaming responses are not wrapped or buffered."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        inbound = None
        for key, value in scope.get("headers", []):
            if key == REQUEST_ID_HEADER.encode("latin-1"):
                inbound = value.decode("latin-1")
                break

        request_id = normalise_request_id(inbound)
        token = _request_id.set(request_id)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != REQUEST_ID_HEADER.encode("latin-1")
                ]
                headers.append((REQUEST_ID_HEADER.encode("latin-1"), request_id.encode("latin-1")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        finally:
            _request_id.reset(token)
