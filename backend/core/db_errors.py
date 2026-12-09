"""Classify database failures so they get the right HTTP response and log line.

The log evidence for the reported outage shows asyncpg failing while resolving
the database host inside ``loop.getaddrinfo``; asyncpg's 60-second connect
timeout then turns that into ``TimeoutError``. The SQLAlchemy pool itself was
never waiting at its checkout stage. Those are different failures and deserve
different names in a log, even though both reach the client as a retryable 503.

Only exceptions that are demonstrably database/network failures are classified.
An arbitrary ``TimeoutError`` or an application bug must not be turned into
"database unavailable".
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
    InterfaceError,
    OperationalError,
    SQLAlchemyError,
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

_CONNECTION_ERRORS = (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)
_DNS_FRAMES = frozenset({"getaddrinfo", "_ensure_resolved"})
# A bare asyncpg ``TimeoutError`` is not wrapped in SQLAlchemyError: SQLAlchemy
# lets it pass through while establishing a connection. To avoid labelling an
# unrelated timeout as a database outage, a non-SQLAlchemy exception is only
# trusted when its traceback shows a database driver's connection path.
_DATABASE_CONNECTION_FRAMES = frozenset(
    {
        "_connect",
        "_connect_addr",
        "__connect_addr",
        "_create_ssl_connection",
        "_ensure_resolved",
        "connect",
        "connect_async",
        "create_connection",
    }
)

# Last-resort message matching for wrapped errors whose original exception has
# been replaced by SQLAlchemy. Patterns are checked in order; the pool message
# must win over the generic "connection timed out" wording.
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


def _traceback_mentions_dns(exc: BaseException) -> bool:
    """True when the exception was raised while awaiting a DNS lookup."""
    if exc.__traceback__ is None:
        return False
    return any(
        frame.name in _DNS_FRAMES for frame in traceback.extract_tb(exc.__traceback__)
    )


def _chain_mentions_dns(exc: BaseException) -> bool:
    return any(
        _traceback_mentions_dns(current)
        for current in _iter_exception_chain(exc)
    )


def _traceback_mentions_database_connection(exc: BaseException) -> bool:
    if exc.__traceback__ is None:
        return False

    for frame in traceback.extract_tb(exc.__traceback__):
        normalized = frame.filename.replace("\\", "/").lower()
        if "/asyncpg/" in normalized or "/psycopg" in normalized:
            return True
        if frame.name in _DATABASE_CONNECTION_FRAMES and (
            "/sqlalchemy/" in normalized or "/asyncio/" in normalized
        ):
            return True
    return False


def _chain_mentions_database_connection(exc: BaseException) -> bool:
    return any(
        _traceback_mentions_database_connection(current)
        for current in _iter_exception_chain(exc)
    )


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
    and interfere with FastAPI's cancellation handling. A ``TimeoutError`` is
    still classified when it is the outer exception, because that is how asyncpg
    reports its own connect timeout even though its inner cause is a cancelled
    ``getaddrinfo`` call.

    Only exceptions that are demonstrably database/network failures are
    classified. SQLAlchemy wraps most driver errors, but it lets asyncpg's bare
    ``TimeoutError`` pass through during connection establishment. For those
    unwrapped types the traceback must show a database driver or the asyncio
    connection path; an unrelated application timeout is not an outage.
    """
    if isinstance(exc, asyncio.CancelledError):
        return None

    dns_failure = _chain_mentions_dns(exc)
    trusted = (
        isinstance(exc, SQLAlchemyError)
        or dns_failure
        or _chain_mentions_database_connection(exc)
    )

    for current in _iter_exception_chain(exc):
        if isinstance(current, asyncio.CancelledError):
            continue

        if isinstance(current, SQLAlchemyError):
            trusted = True
            if isinstance(current, SQLAlchemyTimeoutError):
                message = str(current).lower()
                if "pool" in message or "queuepool" in message:
                    return POOL_CHECKOUT_TIMEOUT
            continue

        if isinstance(current, socket.gaierror):
            return DNS_RESOLUTION if trusted else None

        if isinstance(current, ConnectionRefusedError):
            return CONNECTION_REFUSED if trusted else None

        if isinstance(current, _CONNECTION_ERRORS):
            return CONNECTION_LOST if trusted else None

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

        if isinstance(current, (OperationalError, InterfaceError)):
            trusted = True
            continue

        if isinstance(current, TimeoutError):
            # asyncpg's connect timeout wraps a cancelled getaddrinfo call. The
            # DNS frame is on the inner CancelledError, so the whole chain is
            # inspected rather than just this exception's own traceback.
            if dns_failure:
                return DNS_RESOLUTION_TIMEOUT
            return CONNECTION_TIMEOUT if trusted else None

        if isinstance(current, OSError):
            if current.errno == errno.ECONNREFUSED:
                return CONNECTION_REFUSED if trusted else None
            if current.errno in (
                errno.ECONNRESET,
                errno.ENETRESET,
                errno.ECONNABORTED,
                errno.EPIPE,
            ):
                return CONNECTION_LOST if trusted else None

    if trusted:
        return _classify_message(str(exc))
    return None
