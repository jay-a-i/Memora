"""Classify database failures so they get the right HTTP response and log line.

The classifier must answer one narrow question: did this exception originate
while connecting to PostgreSQL? DNS failures, timeouts and refused connections
happen for every external service (Cohere, OpenRouter, Tavily, SMTP), so their
presence alone is not evidence of a database outage.

Evidence is taken from the complete exception chain:

* SQLAlchemy's ``DBAPIError`` family (including ``OperationalError`` and
  ``InterfaceError``) confirms that a database driver was involved.
* A traceback frame inside the ``asyncpg`` or ``psycopg`` package confirms that
  the low-level failure happened in a database driver's connection path.
* asyncpg's typed connection exceptions identify server, auth and capacity
  failures even when SQLAlchemy has not wrapped them.

Generic asyncio/socket frames such as ``getaddrinfo`` are useful only as a
secondary signal *inside* the database driver's own traceback. They are never
accepted on their own.

Only exceptions with that evidence are classified. An arbitrary
``TimeoutError``, an IntegrityError, or an application bug must not be turned
into "database unavailable". Cancellation is never classified.
"""

from __future__ import annotations

import asyncio
import errno
import socket
import traceback
from collections.abc import Iterator

from asyncpg.exceptions import (
    AdminShutdownError,
    CannotConnectNowError,
    ConnectionDoesNotExistError,
    InsufficientPrivilegeError,
    InvalidAuthorizationSpecificationError,
    InvalidPasswordError,
    PostgresConnectionError,
    TooManyConnectionsError,
)
from sqlalchemy.exc import (
    DBAPIError,
    TimeoutError as SQLAlchemyTimeoutError,
)

# Client-facing text for a database that cannot be reached. It deliberately
# says nothing about hosts, ports, drivers or credentials.
DATABASE_UNAVAILABLE_MESSAGE = (
    "Memora is temporarily unable to reach its database. Please try again shortly."
)
DATABASE_RETRY_AFTER_SECONDS = 5

DNS_RESOLUTION = "dns_resolution"
DNS_RESOLUTION_TIMEOUT = "dns_resolution_timeout"
CONNECTION_TIMEOUT = "connection_timeout"
CONNECTION_REFUSED = "connection_refused"
CONNECTION_LOST = "connection_lost"
SERVER_UNAVAILABLE = "server_unavailable"
CONNECTION_LIMIT = "connection_limit"
AUTHENTICATION_FAILED = "authentication_failed"
POOL_CHECKOUT_TIMEOUT = "pool_checkout_timeout"

# Authentication failures are configuration problems, not temporary outages.
# The HTTP layer returns 500 for them and does not tell clients to retry.
NON_RETRYABLE_CATEGORIES = frozenset({AUTHENTICATION_FAILED})

_CONNECTION_ERRORS = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
_DRIVER_PATH_MARKERS = ("/asyncpg/", "/psycopg/", "/psycopg2/")
# asyncpg normally resolves the host through ``loop.getaddrinfo``. These names
# are only treated as DNS evidence when the frame is inside the driver package.
_DNS_FRAME_NAMES = frozenset({"getaddrinfo", "_ensure_resolved"})

# Message matching is a last resort for wrapped errors whose original exception
# is not informative (for example a psycopg error converted to a string). It is
# only consulted when the chain already contains database evidence. Patterns
# are checked in order; the pool message must win over generic timeout text.
_MESSAGE_CATEGORIES: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        POOL_CHECKOUT_TIMEOUT,
        ("queuepool", "pool limit", "connection pool is full", "pool timed out"),
    ),
    (
        DNS_RESOLUTION,
        (
            "could not translate host name",
            "name or service not known",
            "temporary failure in name resolution",
            "nodename nor servname",
            "getaddrinfo failed",
            "no address associated with hostname",
        ),
    ),
    (
        AUTHENTICATION_FAILED,
        (
            "password authentication failed",
            "no password supplied",
            "authentication failed",
        ),
    ),
    (
        CONNECTION_LIMIT,
        ("too many connections", "remaining connection slots are reserved"),
    ),
    (
        SERVER_UNAVAILABLE,
        (
            "cannot connect now",
            "the database system is starting up",
            "the database system is shutting down",
            "server closed the connection",
        ),
    ),
    (
        CONNECTION_REFUSED,
        ("connection refused", "connect call failed"),
    ),
    (
        CONNECTION_LOST,
        (
            "connection was closed",
            "connection is closed",
            "connection reset",
            "broken pipe",
            "server disconnected",
        ),
    ),
    (CONNECTION_TIMEOUT, ("connection timed out", "timed out during connection")),
)


def _iter_exception_chain(exc: BaseException) -> Iterator[BaseException]:
    """Yields the outer exception and every linked cause/original."""
    stack: list[BaseException] = [exc]
    seen: set[int] = set()

    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current

        if isinstance(current, DBAPIError) and current.orig is not None:
            stack.append(current.orig)

        linked = current.__cause__ or current.__context__
        if linked is not None:
            stack.append(linked)


def _frames(exc: BaseException) -> Iterator[tuple[str, str]]:
    """Yields normalized ``(function_name, filename)`` pairs."""
    if exc.__traceback__ is None:
        return
    for frame in traceback.extract_tb(exc.__traceback__):
        yield frame.name, frame.filename.replace("\\", "/").lower()


def _has_driver_traceback(chain: list[BaseException]) -> bool:
    """True when any frame belongs to a PostgreSQL driver package."""
    for current in chain:
        for _, filename in _frames(current):
            if any(marker in filename for marker in _DRIVER_PATH_MARKERS):
                return True
    return False


def _has_dbapi_context(chain: list[BaseException]) -> bool:
    """True when SQLAlchemy wrapped the failure as a database driver error.

    ``DBAPIError`` is the common parent of OperationalError, InterfaceError and
    IntegrityError. It proves a driver was involved, but not that the failure
    is connectivity-related; the individual exception types and messages below
    still have to identify a connection problem.
    """
    return any(isinstance(current, DBAPIError) for current in chain)


def _is_dns_timeout(chain: list[BaseException]) -> bool:
    """True when the driver was resolving a hostname when the timeout fired.

    A generic ``getaddrinfo`` frame is not enough. The frame must be inside the
    driver package, which keeps HTTP-library DNS timeouts out of this category.
    """
    for current in chain:
        for name, filename in _frames(current):
            if (
                name in _DNS_FRAME_NAMES
                and any(marker in filename for marker in _DRIVER_PATH_MARKERS)
            ):
                return True
        message = str(current).lower()
        if "name or service not known" in message or "nodename nor servname" in message:
            return True
    return False


def _classify_message(message: str) -> str | None:
    lowered = message.lower()
    for category, patterns in _MESSAGE_CATEGORIES:
        if any(pattern in lowered for pattern in patterns):
            return category
    return None


def classify_database_error(exc: BaseException) -> str | None:
    """Returns a stable failure category, or None if this is not a DB outage.

    ``asyncio.CancelledError`` is intentionally not classified. If the top-level
    exception is cancellation, the client disconnected or the request was
    aborted; turning that into a database outage would both mislead operators
    and interfere with FastAPI's cancellation handling.

    SQLAlchemy wraps most driver errors, but lets some asyncpg exceptions pass
    through unwrapped during connection establishment. Both macro shapes are
    supported, and both require database-specific evidence.
    """
    if isinstance(exc, asyncio.CancelledError):
        return None

    chain = list(_iter_exception_chain(exc))
    # A cancellation linked to a database wrapper means the operation was
    # aborted, not that the database was unavailable. The only exception is a
    # driver timeout whose internal implementation uses CancelledError while
    # still carrying driver/DNS evidence; that is handled by the TimeoutError
    # branch below.
    driver_traceback = _has_driver_traceback(chain)
    sqlalchemy_context = _has_dbapi_context(chain)
    trusted = driver_traceback or sqlalchemy_context

    for current in chain:
        if isinstance(current, asyncio.CancelledError):
            continue

        if isinstance(current, SQLAlchemyTimeoutError):
            # SQLAlchemy's TimeoutError is the pool checkout timeout. It is
            # distinct from a TCP/DNS connect timeout and is already retryable.
            return POOL_CHECKOUT_TIMEOUT

        if isinstance(current, (InvalidPasswordError, InvalidAuthorizationSpecificationError)):
            return AUTHENTICATION_FAILED

        if isinstance(current, InsufficientPrivilegeError):
            return AUTHENTICATION_FAILED

        if isinstance(current, TooManyConnectionsError):
            return CONNECTION_LIMIT

        if isinstance(current, (CannotConnectNowError, AdminShutdownError)):
            return SERVER_UNAVAILABLE

        if isinstance(current, (ConnectionDoesNotExistError, PostgresConnectionError)):
            return CONNECTION_LOST

        if isinstance(current, socket.gaierror):
            if trusted:
                return DNS_RESOLUTION
            continue

        if isinstance(current, ConnectionRefusedError):
            if trusted:
                return CONNECTION_REFUSED
            continue

        if isinstance(current, _CONNECTION_ERRORS):
            if trusted:
                return CONNECTION_LOST
            continue

        if isinstance(current, TimeoutError):
            if not trusted:
                continue
            if _is_dns_timeout(chain):
                return DNS_RESOLUTION_TIMEOUT
            return CONNECTION_TIMEOUT

        if isinstance(current, OSError):
            if not trusted:
                continue
            if current.errno == errno.ECONNREFUSED:
                return CONNECTION_REFUSED
            if current.errno in (
                errno.ECONNRESET,
                errno.ENETRESET,
                errno.ECONNABORTED,
                errno.EPIPE,
            ):
                return CONNECTION_LOST

    if trusted:
        return _classify_message(str(exc))
    return None
