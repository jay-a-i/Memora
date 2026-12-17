import json
import logging
from http.cookies import SimpleCookie
from typing import Final

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core._limiter import check_upload_ip_rate_limit
from core.config import settings

logger = logging.getLogger(__name__)


_UNSAFE_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_TRUSTED_FETCH_SITES: Final[frozenset[str]] = frozenset({"same-origin", "none"})

# The upload body is parsed by FastAPI before endpoint dependencies run, so an
# unauthenticated or oversized request would otherwise be spooled to disk
# before ``get_current_user`` or ``MAX_UPLOAD_BYTES`` gets a chance to reject
# it. This middleware is deliberately pure ASGI (not BaseHTTPMiddleware) so it
# sees the body stream as the application reads it.
UPLOAD_PATH: Final[str] = "/api/v1/documents/upload"
# Razorpay's server-to-server webhook has no browser Origin and is
# authenticated by its own HMAC signature, so only this exact path skips the
# browser-origin check. The JSON body guard still bounds its body.
RAZORPAY_WEBHOOK_PATH: Final[str] = "/api/v1/billing/webhooks/razorpay"
SESSION_COOKIE_NAME: Final[str] = "memora_session"
# Multipart boundaries and part headers are small; this allowance keeps a file
# exactly at MAX_UPLOAD_BYTES acceptable without letting an oversized request
# pass the Content-Length fast path.
_MULTIPART_OVERHEAD_ALLOWANCE: Final[int] = 64 * 1024


class _UploadBodyTooLarge(BaseException):
    """Internal sentinel; BaseException keeps Starlette's 500 handler out of it."""


class _JsonBodyTooLarge(BaseException):
    """Internal sentinel for the JSON body guard (see _UploadBodyTooLarge)."""


def _header(scope: Scope, name: bytes) -> bytes | None:
    for key, value in scope.get("headers", []):
        if key.lower() == name:
            return value
    return None


def _has_session_cookie(scope: Scope) -> bool:
    """Cheap cookie-presence check only; full validation still runs later."""
    for key, value in scope.get("headers", []):
        if key.lower() != b"cookie":
            continue
        try:
            cookies = SimpleCookie()
            cookies.load(value.decode("latin-1"))
        except Exception:
            continue
        if SESSION_COOKIE_NAME in cookies:
            return True
    return False


def _client_host(scope: Scope) -> str:
    """The client IP after Uvicorn's trusted-proxy handling.

    Uvicorn rewrites ``scope["client"]`` from X-Forwarded-For only for
    configured FORWARDED_ALLOW_IPS, so the proxy must be configured and listed
    there; otherwise every request appears to come from the proxy.
    """
    client = scope.get("client")
    return client[0] if client else "unknown"


async def _send_json(
    send: Send,
    status_code: int,
    detail: str,
    headers: dict[str, str] | None = None,
) -> None:
    body = json.dumps({"detail": detail}).encode("utf-8")
    response_headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
    ]
    for name, value in (headers or {}).items():
        response_headers.append((name.lower().encode("ascii"), value.encode("latin-1")))
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": response_headers,
        }
    )
    await send({"type": "http.response.body", "body": body})


class UploadGuardMiddleware:
    """Reject unauthenticated or oversized uploads before the body is parsed.

    * No session cookie at all -> 401 without reading the body.
    * ``Content-Length`` above ``MAX_UPLOAD_BYTES`` plus a small multipart
      allowance -> 413 without reading the body.
    * A chunked body with no usable length is counted as it streams; exceeding
      the same cap aborts the request with 413.

    Full authentication and the exact per-file size check still run in the
    endpoint. This is an early, cheap gate, not a replacement for them.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope.get("type") != "http"
            or scope.get("method") != "POST"
            or scope.get("path") != UPLOAD_PATH
        ):
            await self.app(scope, receive, send)
            return

        if not _has_session_cookie(scope):
            await _send_json(send, status.HTTP_401_UNAUTHORIZED, "Not authenticated")
            return

        cap = settings.MAX_UPLOAD_BYTES + _MULTIPART_OVERHEAD_ALLOWANCE
        raw_length = _header(scope, b"content-length")
        if raw_length is not None:
            try:
                declared_length = int(raw_length)
            except ValueError:
                declared_length = None
            if declared_length is not None and declared_length > cap:
                await _send_json(
                    send,
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    f"File exceeds the {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
                )
                return

        # A session cookie can be forged. Rate-limit the source IP before any
        # body byte is read so a fake cookie cannot cost MAX_UPLOAD_BYTES per
        # request. Authentication and the per-user hourly limit still run in
        # the endpoint after parsing.
        try:
            await check_upload_ip_rate_limit(_client_host(scope))
        except HTTPException as exc:
            await _send_json(send, exc.status_code, str(exc.detail), headers=exc.headers)
            return

        received = 0
        response_started = False

        async def guarded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > cap:
                    raise _UploadBodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except _UploadBodyTooLarge:
            if response_started:
                # The application already committed a response; there is no
                # safe way to replace its status now. The endpoint's own
                # running-total check will still reject the file.
                logger.warning("Upload exceeded the cap after a response had started")
                return
            await _send_json(
                send,
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"File exceeds the {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.",
            )


class JsonBodyGuardMiddleware:
    """Bound every non-multipart request body before it is parsed.

    Mirrors the upload guard's two checks with ``MAX_JSON_BODY_BYTES``:

    * ``Content-Length`` above the cap -> 413 without reading the body.
    * A chunked body counted as it streams; exceeding the cap aborts with
      413 (a started response is left to the endpoint's own checks).

    Multipart requests and the upload path itself are untouched — the
    upload guard owns those, including its larger allowance. Requests with
    neither a length nor a transfer-encoding header carry no body to bound
    and pass straight through.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or scope.get("path") == UPLOAD_PATH:
            await self.app(scope, receive, send)
            return

        content_type = (_header(scope, b"content-type") or b"").decode(
            "latin-1"
        ).lower()
        if content_type.startswith("multipart/form-data"):
            await self.app(scope, receive, send)
            return

        raw_length = _header(scope, b"content-length")
        has_transfer_encoding = _header(scope, b"transfer-encoding") is not None
        if raw_length is None and not has_transfer_encoding:
            await self.app(scope, receive, send)
            return

        cap = settings.MAX_JSON_BODY_BYTES
        if raw_length is not None:
            try:
                declared_length = int(raw_length)
            except ValueError:
                declared_length = None
            if declared_length is not None and declared_length > cap:
                await _send_json(
                    send,
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    f"Request body exceeds the {cap} byte limit.",
                )
                return

        received = 0
        response_started = False

        async def guarded_receive() -> Message:
            nonlocal received
            message = await receive()
            if message.get("type") == "http.request":
                received += len(message.get("body", b""))
                if received > cap:
                    raise _JsonBodyTooLarge
            return message

        async def guarded_send(message: Message) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, guarded_receive, guarded_send)
        except _JsonBodyTooLarge:
            if response_started:
                logger.warning("JSON body exceeded the cap after a response had started")
                return
            await _send_json(
                send,
                status.HTTP_413_CONTENT_TOO_LARGE,
                f"Request body exceeds the {cap} byte limit.",
            )


class TrustedOriginMiddleware(BaseHTTPMiddleware):
    """Reject cross-site state-changing requests.

    Session cookies are sent automatically by the browser, so CORS alone is
    not a CSRF defence. Every unsafe request is checked centrally here:

    * If ``Origin`` is present it must match one of the configured frontend
      origins exactly (after removing a trailing slash). A contradictory
      ``Sec-Fetch-Site: cross-site`` is rejected even when the Origin is on
      the allow-list, because a browser cannot legitimately produce that
      combination for an allowed origin.
    * If ``Origin`` is absent, ``Sec-Fetch-Site`` is consulted when the
      browser provides it. Values other than ``same-origin`` and ``none``
      are rejected.
    * A request with neither header is allowed. This is deliberate: modern
      browsers send ``Origin`` on every unsafe cross-site request, so a
      request that omits both headers is a non-browser client (curl, a
      server-to-server call, a CLI) that cannot be used to ride a victim's
      browser cookies. Requiring a header here would break those clients
      without adding CSRF protection.

    Preflight ``OPTIONS`` requests are never blocked, so CORS continues to
    work for legitimate frontends.
    """

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        if request.method not in _UNSAFE_METHODS:
            return await call_next(request)

        if request.url.path == RAZORPAY_WEBHOOK_PATH:
            return await call_next(request)

        origin = request.headers.get("origin")
        fetch_site = request.headers.get("sec-fetch-site")

        if origin is not None:
            if origin.rstrip("/") not in settings.CORS_ORIGINS:
                logger.warning(
                    "Rejected state-changing request from untrusted origin %r on %s %s",
                    origin,
                    request.method,
                    request.url.path,
                )
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Request origin is not allowed."},
                )

            if fetch_site == "cross-site":
                logger.warning(
                    "Rejected state-changing request with contradictory Origin and "
                    "Sec-Fetch-Site=cross-site on %s %s",
                    request.method,
                    request.url.path,
                )
                return JSONResponse(
                    status_code=status.HTTP_403_FORBIDDEN,
                    content={"detail": "Request origin is not allowed."},
                )

            return await call_next(request)

        if fetch_site is not None and fetch_site not in _TRUSTED_FETCH_SITES:
            logger.warning(
                "Rejected state-changing request with Sec-Fetch-Site=%r on %s %s",
                fetch_site,
                request.method,
                request.url.path,
            )
            return JSONResponse(
                status_code=status.HTTP_403_FORBIDDEN,
                content={"detail": "Request origin is not allowed."},
            )

        return await call_next(request)
