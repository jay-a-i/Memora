import logging
from typing import Final

from fastapi import Request, status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from core.config import settings

logger = logging.getLogger(__name__)


_UNSAFE_METHODS: Final[frozenset[str]] = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_TRUSTED_FETCH_SITES: Final[frozenset[str]] = frozenset({"same-origin", "none"})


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
