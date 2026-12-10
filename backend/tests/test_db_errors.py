from __future__ import annotations

import asyncio
import socket
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import httpx
import pytest
from asyncpg.exceptions import (
    CannotConnectNowError,
    InvalidPasswordError,
    TooManyConnectionsError,
)
from fastapi import Depends, FastAPI
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError

from api.v1.dependencies import get_current_user
from api.v1.endpoints import health as health_endpoints
from core import DATABASE_UNAVAILABLE_MESSAGE, classify_database_error
from db import User, check_db_health, get_db
from server import _database_error_handler, app as server_app, unhandled_exception_handler
from tests.support import FakeDB, FakeResult

ASYNC_DB_PATH = "/venv/lib/python3.12/site-packages/asyncpg/connect_utils.py"
HTTPX_PATH = "/venv/lib/python3.12/site-packages/httpx/_transports/default.py"
COHERE_PATH = "/venv/lib/python3.12/site-packages/cohere/client.py"
SMTP_PATH = "/venv/lib/python3.12/site-packages/aiosmtplib/smtp.py"


def _raise_in_frame(exc: BaseException, *, path: str, name: str) -> BaseException:
    """Raises ``exc`` from a function with a chosen filename and frame name.

    This lets a test construct the exact traceback shape a third-party library
    produces without relying on that library's private functions.
    """
    namespace: dict[str, object] = {"_exc": exc}
    source = f"def {name}():\n    raise _exc\n"
    exec(compile(source, path, "exec"), namespace)
    try:
        namespace[name]()
    except BaseException as caught:  # noqa: BLE001 - the point is to capture it
        return caught
    raise AssertionError("unreachable")


def _asyncpg_timeout(name: str = "_connect_addr") -> BaseException:
    return _raise_in_frame(
        TimeoutError("connect timed out"),
        path=ASYNC_DB_PATH,
        name=name,
    )


def _asyncpg_dns_timeout() -> BaseException:
    return _raise_in_frame(
        TimeoutError("connect timed out"),
        path=ASYNC_DB_PATH,
        name="_ensure_resolved",
    )


def _operational(orig: BaseException | None, message: str = "connection failed") -> OperationalError:
    return OperationalError(message, {}, orig)


class ExplodingDB(FakeDB):
    def __init__(self, error: BaseException) -> None:
        super().__init__()
        self.error = error

    async def execute(self, statement, params=None):
        raise self.error


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def test_postgres_dns_failure_is_classified():
    error = _operational(socket.gaierror(-2, "Name or service not known"))

    assert classify_database_error(error) == "dns_resolution"


def test_bare_asyncpg_dns_timeout_is_classified():
    """asyncpg can surface a connect timeout without SQLAlchemy wrapping it."""
    inner = _asyncpg_dns_timeout()
    outer = TimeoutError()
    outer.__cause__ = inner

    assert classify_database_error(outer) == "dns_resolution_timeout"


def test_postgres_connection_timeout_is_classified():
    assert classify_database_error(_operational(_asyncpg_timeout())) == "connection_timeout"
    assert classify_database_error(_asyncpg_timeout()) == "connection_timeout"


def test_postgres_connection_refusal_is_classified():
    assert (
        classify_database_error(_operational(ConnectionRefusedError()))
        == "connection_refused"
    )
    bare = _raise_in_frame(
        ConnectionRefusedError(),
        path=ASYNC_DB_PATH,
        name="_connect_addr",
    )
    assert classify_database_error(bare) == "connection_refused"


def test_postgres_connection_lost_is_classified():
    assert classify_database_error(_operational(ConnectionResetError())) == "connection_lost"


def test_pool_checkout_timeout_is_not_reported_as_connect_timeout():
    error = SQLAlchemyTimeoutError(
        "QueuePool limit of size 5 overflow 0 reached, connection timed out, timeout 10"
    )

    assert classify_database_error(error) == "pool_checkout_timeout"


@pytest.mark.parametrize(
    "error, expected",
    [
        (CannotConnectNowError("the database system is starting up"), "server_unavailable"),
        (TooManyConnectionsError("too many connections"), "connection_limit"),
        (InvalidPasswordError("password authentication failed"), "authentication_failed"),
    ],
)
def test_typed_asyncpg_connection_errors_are_classified(error, expected):
    assert classify_database_error(error) == expected


def test_authentication_failure_from_a_wrapped_driver_error_is_classified():
    error = _operational(InvalidPasswordError("password authentication failed"))

    assert classify_database_error(error) == "authentication_failed"


def test_non_connectivity_sqlalchemy_errors_are_not_classified():
    assert classify_database_error(IntegrityError("INSERT", {}, Exception("duplicate key"))) is None
    assert (
        classify_database_error(
            OperationalError("SELECT", {}, Exception("relation does not exist"))
        )
        is None
    )


def test_unrelated_dns_failures_are_not_database_outages():
    cohere = _raise_in_frame(
        socket.gaierror(-2, "Name or service not known"),
        path=COHERE_PATH,
        name="_request",
    )
    smtp = _raise_in_frame(
        socket.gaierror(-2, "Name or service not known"),
        path=SMTP_PATH,
        name="connect",
    )
    generic = socket.gaierror(-2, "Name or service not known")

    assert classify_database_error(cohere) is None
    assert classify_database_error(smtp) is None
    assert classify_database_error(generic) is None


def test_external_service_timeouts_are_not_database_outages():
    openrouter = _raise_in_frame(
        TimeoutError("the operation timed out"),
        path=HTTPX_PATH,
        name="map_httpcore_exceptions",
    )

    assert classify_database_error(openrouter) is None
    assert classify_database_error(TimeoutError("the language model timed out")) is None
    assert classify_database_error(asyncio.TimeoutError("queue wait expired")) is None


def test_cancellation_is_not_classified_as_a_database_outage():
    error = OperationalError("SELECT", {}, None)
    error.__cause__ = asyncio.CancelledError()

    assert classify_database_error(asyncio.CancelledError()) is None
    assert classify_database_error(error) is None


# ---------------------------------------------------------------------------
# HTTP handling
# ---------------------------------------------------------------------------


async def test_database_handler_returns_503_without_leaking_connection_details():
    app = FastAPI()
    app.add_exception_handler(SQLAlchemyError, _database_error_handler)

    @app.get("/boom")
    async def boom():
        raise _operational(
            socket.gaierror(-2, "Name or service not known"),
            "could not connect to postgresql://memora:super-secret@db.internal:5432/memora",
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_MESSAGE}
    body = response.text.lower()
    for secret in ("postgresql://", "super-secret", "db.internal", "traceback"):
        assert secret not in body


async def test_database_handler_keeps_application_errors_as_500():
    app = FastAPI()
    app.add_exception_handler(SQLAlchemyError, _database_error_handler)

    @app.get("/boom")
    async def boom():
        raise IntegrityError("INSERT", {}, Exception("duplicate key"))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Please try again later."}


async def test_database_authentication_failure_is_not_retryable_503():
    app = FastAPI()
    app.add_exception_handler(SQLAlchemyError, _database_error_handler)

    @app.get("/boom")
    async def boom():
        raise _operational(InvalidPasswordError("password authentication failed"))

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Please try again later."}
    assert "retry-after" not in response.headers


async def test_global_handler_turns_a_bare_asyncpg_timeout_into_503():
    app = FastAPI()
    app.add_exception_handler(Exception, unhandled_exception_handler)

    @app.get("/boom")
    async def boom():
        inner = _asyncpg_dns_timeout()
        outer = TimeoutError()
        outer.__cause__ = inner
        raise outer

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_MESSAGE}


async def test_registered_timeout_handler_handles_the_bare_asyncpg_shape():
    app = FastAPI()
    app.add_exception_handler(TimeoutError, _database_error_handler)

    @app.get("/boom")
    async def boom():
        inner = _asyncpg_dns_timeout()
        outer = TimeoutError()
        outer.__cause__ = inner
        raise outer

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"


async def test_registered_timeout_handler_keeps_unrelated_timeouts_as_500():
    app = FastAPI()
    app.add_exception_handler(TimeoutError, _database_error_handler)

    @app.get("/boom")
    async def boom():
        raise TimeoutError("the language model timed out")

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500
    assert response.json() == {"detail": "Please try again later."}


async def test_registered_dns_handler_returns_503_for_an_asyncpg_gaierror():
    app = FastAPI()
    app.add_exception_handler(socket.gaierror, _database_error_handler)

    @app.get("/boom")
    async def boom():
        raise _raise_in_frame(
            socket.gaierror(-2, "Name or service not known"),
            path=ASYNC_DB_PATH,
            name="_connect_addr",
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_MESSAGE}


async def test_registered_dns_handler_keeps_external_gaierror_as_500():
    app = FastAPI()
    app.add_exception_handler(socket.gaierror, _database_error_handler)

    @app.get("/boom")
    async def boom():
        raise _raise_in_frame(
            socket.gaierror(-2, "Name or service not known"),
            path=COHERE_PATH,
            name="_request",
        )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500


async def test_global_handler_keeps_an_unrelated_timeout_as_500():
    app = FastAPI()
    app.add_exception_handler(Exception, unhandled_exception_handler)

    @app.get("/boom")
    async def boom():
        raise TimeoutError("the language model timed out")

    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/boom")

    assert response.status_code == 500


@asynccontextmanager
async def _auth_client(db: FakeDB):
    app = FastAPI()
    app.add_exception_handler(SQLAlchemyError, _database_error_handler)

    @app.get("/protected")
    async def protected(user: User = Depends(get_current_user)):
        return {"user_id": str(user.id)}

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        client.cookies.set("memora_session", "any-session-token")
        yield client


async def test_authentication_dependency_database_failure_is_503():
    db = ExplodingDB(_operational(_asyncpg_dns_timeout()))

    async with _auth_client(db) as client:
        response = await client.get("/protected")

    assert response.status_code == 503
    assert response.json() == {"detail": DATABASE_UNAVAILABLE_MESSAGE}


async def test_authentication_dependency_keeps_401_for_a_missing_session():
    db = FakeDB(lambda statement: FakeResult([]))

    async with _auth_client(db) as client:
        response = await client.get("/protected")

    assert response.status_code == 401
    assert "Invalid or expired session" in response.text


# ---------------------------------------------------------------------------
# Readiness and configuration
# ---------------------------------------------------------------------------


async def test_health_check_reports_a_reason_without_driver_detail():
    error = _operational(
        socket.gaierror(-2, "Name or service not known"),
        "postgresql://memora:super-secret@db.internal/memora",
    )
    db = ExplodingDB(error)

    result = await check_db_health(db)

    assert result["status"] == "unhealthy"
    assert result["reason"] == "dns_resolution"
    assert "error" not in result
    assert "super-secret" not in str(result)
    assert "db.internal" not in str(result)


async def test_health_check_healthy_with_a_working_session():
    result = await check_db_health(FakeDB())

    assert result == {"status": "healthy", "database": "connected"}


async def test_readiness_paths_return_503_while_liveness_stays_200(monkeypatch):
    async def unhealthy() -> dict[str, str]:
        return {
            "status": "unhealthy",
            "database": "disconnected",
            "reason": "dns_resolution",
        }

    monkeypatch.setattr(health_endpoints, "check_db_health", unhealthy)

    transport = httpx.ASGITransport(app=server_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        readiness = await client.get("/health")
        api_readiness = await client.get("/api/v1/health/")
        liveness = await client.get("/health/live")
        api_liveness = await client.get("/api/v1/health/live")

    assert readiness.status_code == 503
    assert api_readiness.status_code == 503
    assert liveness.status_code == 200
    assert api_liveness.status_code == 200
    assert liveness.json()["status"] == "alive"


def test_engine_uses_the_configured_pool_limits():
    from core import settings
    from db import engine

    pool = engine.pool
    assert pool._max_overflow == settings.DB_MAX_OVERFLOW
    assert pool._timeout == settings.DB_POOL_TIMEOUT
    assert pool._recycle == settings.DB_POOL_RECYCLE
    assert pool._pre_ping is settings.DB_POOL_PRE_PING


def test_health_check_does_not_swallow_cancellation(monkeypatch):
    """A cancelled readiness probe must propagate, not become 'unhealthy'."""

    class CancelledDB(FakeDB):
        async def execute(self, statement, params=None):
            raise asyncio.CancelledError()

    async def probe():
        with pytest.raises(asyncio.CancelledError):
            await check_db_health(CancelledDB())

    asyncio.run(probe())


async def test_readiness_does_not_call_the_database_twice(monkeypatch):
    probe = AsyncMock(return_value={"status": "healthy", "database": "connected"})
    monkeypatch.setattr(health_endpoints, "check_db_health", probe)

    transport = httpx.ASGITransport(app=server_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    probe.assert_awaited_once()
