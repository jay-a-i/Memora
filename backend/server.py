import asyncio
import json
import logging
import socket
import sys
from contextlib import asynccontextmanager
from decimal import Decimal
from logging.handlers import RotatingFileHandler

import uvicorn
from fastapi import FastAPI, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from limits.errors import StorageError
from redis.exceptions import RedisError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from sqlalchemy.exc import SQLAlchemyError

from agent import checkpointer_manager, get_graph
from api import router
from api.v1.endpoints.chat import wait_for_pending_settles
from api.v1.endpoints.health import build_readiness, liveness_payload
from core import (
    DATABASE_RETRY_AFTER_SECONDS,
    DATABASE_UNAVAILABLE_MESSAGE,
    GRAPH_RECURSION_LIMIT,
    NON_RETRYABLE_CATEGORIES,
    classify_database_error,
    limiter,
    settings,
)
from core.request_context import RequestIDLogFilter, RequestIDMiddleware
from core.security import (
    JsonBodyGuardMiddleware,
    TrustedOriginMiddleware,
    UploadGuardMiddleware,
)
from db import engine
from db.database import verify_embedding_dimensions
from schemas import HealthCheckResponse
from services import (
    AuthTokenPurger,
    StaleIngestionRecovery,
    shutdown_cleanup_tasks,
    worst_case_call_units,
    worst_case_turn_units,
)


class JsonLogFormatter(logging.Formatter):
    """One JSON object per line; the request id is always present."""

    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def _log_formatter() -> logging.Formatter:
    if settings.LOG_FORMAT == "json":
        return JsonLogFormatter()
    return logging.Formatter(
        "%(asctime)s | %(levelname)s | [%(filename)s] | "
        "request_id=%(request_id)s | %(message)s"
    )


def build_handlers() -> list[logging.Handler]:
    """stdout by default; a rotating file only when LOG_FILE is configured."""
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]

    if settings.LOG_FILE:
        handlers.append(
            RotatingFileHandler(
                settings.LOG_FILE,
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
        )

    formatter = _log_formatter()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(RequestIDLogFilter())
    return handlers


def configure_logging() -> None:
    """Attach the application handlers without relying on basicConfig state."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for existing in list(root.handlers):
        root.removeHandler(existing)
    for handler in build_handlers():
        root.addHandler(handler)


configure_logging()

logger = logging.getLogger(__name__)


def _units_as_usd(units: int) -> str:
    """Format charged units as dollars at the configured scale."""
    return format(
        Decimal(units) / Decimal(settings.CREDIT_UNITS_PER_USD),
        ".6f",
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    one_call = worst_case_call_units(settings.LLM)
    one_turn = worst_case_turn_units(settings.LLM, GRAPH_RECURSION_LIMIT)
    logger.info(
        "Worst-case LLM cost (upper bound): one call %s units (~$%s); "
        "one turn at recursion_limit=%s: %s units (~$%s).",
        one_call,
        _units_as_usd(one_call),
        GRAPH_RECURSION_LIMIT,
        one_turn,
        _units_as_usd(one_turn),
    )

    if settings.WEB_CONCURRENCY > 1:
        logger.warning(
            "WEB_CONCURRENCY=%s but this backend assumes exactly one worker: "
            "SessionLock, the ingestion limiter and the recovery loop are "
            "process-local. Use more containers only after redesigning them.",
            settings.WEB_CONCURRENCY,
        )

    try:
        # Refuse to start against a schema whose vector width disagrees with
        # EMBEDDING_DIMENSIONS. This is a check only: migrations never run on
        # startup and must be applied explicitly.
        await verify_embedding_dimensions()

        saver = await checkpointer_manager.start()

        if saver is None:
            raise RuntimeError("PostgreSQL checkpointer initialization failed.")

        app.state.checkpointer = saver
        app.state.graph = get_graph(saver)

        # Recover rows abandoned by a previous process, then keep looking for
        # leases that expire while this process is running. The lease lives in
        # PostgreSQL so any instance can recover another instance's work.
        recovery = StaleIngestionRecovery()
        app.state.ingestion_recovery = recovery
        await recovery.start()

        token_purger = AuthTokenPurger(batch_size=settings.AUTH_TOKEN_PURGE_BATCH_SIZE)
        app.state.auth_token_purger = token_purger
        await token_purger.start()

        logger.info(
            "Database budget per process: API pool %s + overflow %s, "
            "checkpointer pool %s, ingestion concurrency %s.",
            settings.DB_POOL_SIZE,
            settings.DB_MAX_OVERFLOW,
            settings.CHECKPOINTER_POOL_SIZE,
            settings.INGEST_CONCURRENCY,
        )
        logger.info("Backend successfully started.")

        yield

    finally:
        token_purger = getattr(app.state, "auth_token_purger", None)
        if token_purger is not None:
            await token_purger.stop()

        recovery = getattr(app.state, "ingestion_recovery", None)
        if recovery is not None:
            await recovery.stop()

        # Recovery workers have been cancelled. Their cancellation handlers may
        # have scheduled detached status writes and file cleanup; finish those
        # before the engine is disposed, but never wait forever.
        await shutdown_cleanup_tasks(settings.INGEST_SHUTDOWN_TIMEOUT_SECONDS)
        await checkpointer_manager.stop()
        # Shielded chat settlements may outlive their streams; finish them
        # (bounded by the same timeout) before the engine they write through
        # is disposed.
        await wait_for_pending_settles(settings.INGEST_SHUTDOWN_TIMEOUT_SECONDS)
        await engine.dispose()

        logger.info("Backend shutdown complete.")


app = FastAPI(
    title="MEMORA API",
    version=settings.BACKEND_VERSION,
    lifespan=lifespan,
    # Documentation routes are off unless explicitly enabled. The schema can
    # still be generated in tests through app.openapi().
    docs_url="/docs" if settings.ENABLE_API_DOCS else None,
    redoc_url="/redoc" if settings.ENABLE_API_DOCS else None,
    openapi_url="/openapi.json" if settings.ENABLE_API_DOCS else None,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


async def _rate_limit_storage_unavailable_handler(
    request: Request,
    exc: Exception,
) -> JSONResponse:
    """Turn a Redis/limits outage into a retryable 503, never a 429 or a bypass."""
    logger.error(
        "Rate-limit storage unavailable on %s %s: %s",
        request.method,
        request.url.path,
        exc,
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Rate limiting is temporarily unavailable. Please try again shortly."},
        headers={"Retry-After": "5"},
    )


app.add_exception_handler(StorageError, _rate_limit_storage_unavailable_handler)
app.add_exception_handler(RedisError, _rate_limit_storage_unavailable_handler)


async def _database_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Turn only genuine connectivity failures into a retryable 503.

    This handler is registered for ``SQLAlchemyError`` so it also covers errors
    raised while FastAPI is resolving ``get_current_session``, before an endpoint
    body runs. Integrity, programming and data errors keep the generic 500
    path: they are application failures, not a database outage.
    """
    category = classify_database_error(exc)

    if category is None:
        logger.error(
            "Unhandled error on %s %s",
            request.method,
            request.url.path,
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Please try again later."},
        )

    if category in NON_RETRYABLE_CATEGORIES:
        # Bad credentials, a missing role or insufficient privileges will not
        # fix themselves. Returning 503 would make clients retry indefinitely.
        # The exception text may contain a DSN or driver detail, so only the
        # category and request are logged.
        logger.error(
            "Database configuration failure (%s) on %s %s",
            category,
            request.method,
            request.url.path,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "Please try again later."},
        )

    logger.warning(
        "Database unavailable (%s) on %s %s",
        category,
        request.method,
        request.url.path,
        exc_info=(type(exc), exc, exc.__traceback__),
    )
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": DATABASE_UNAVAILABLE_MESSAGE},
        headers={"Retry-After": str(DATABASE_RETRY_AFTER_SECONDS)},
    )


# SQLAlchemyError covers wrapped driver failures and auth/dependency errors.
# asyncpg's connect timeout, some socket failures and DNS resolution errors are
# re-raised unwrapped, so they need their own registrations; otherwise they
# would fall through to the Exception handler, which still sends 500.
app.add_exception_handler(SQLAlchemyError, _database_error_handler)
app.add_exception_handler(TimeoutError, _database_error_handler)
app.add_exception_handler(ConnectionError, _database_error_handler)
app.add_exception_handler(socket.gaierror, _database_error_handler)

# Registered before CORS so CORS remains the outer middleware and still adds
# its headers to a rejected response. The upload guard is innermost: it must
# run before FastAPI parses the multipart body, but after the origin and CORS
# middleware so their headers apply to its early 401/413 responses.
app.add_middleware(UploadGuardMiddleware)
app.add_middleware(JsonBodyGuardMiddleware)
app.add_middleware(TrustedOriginMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    # Exact methods and request headers the browser client uses. Accept is
    # CORS-safelisted but listed for clarity; Content-Type is required for
    # JSON and X-Request-ID lets clients correlate a request.
    allow_methods=["GET", "POST", "DELETE", "PATCH"],
    allow_headers=["Accept", "Content-Type", "X-Request-ID"],
    expose_headers=["Retry-After"],
)
# Outermost middleware: every log line emitted while handling a request,
# including early 401/413/429/503 responses, carries the same request id.
app.add_middleware(RequestIDMiddleware)

app.include_router(router, prefix="/api/v1")


@app.get("/", tags=["Health"], summary="Service metadata")
async def root():
    """Unauthenticated service banner, useful for confirming the API is up."""
    return {
        "project": settings.PROJECT_NAME,
        "version": settings.BACKEND_VERSION,
    }


@app.get(
    "/health",
    tags=["Health"],
    summary="Service and database readiness",
    response_model=HealthCheckResponse,
)
async def health_root(response: Response):
    """Root-level readiness endpoint so external health checkers don't get 404s.

    Mirrors /api/v1/health/ and returns 503 when PostgreSQL is unavailable.
    """
    return await build_readiness(response)


@app.get("/health/live", tags=["Health"], summary="Process liveness")
async def health_live() -> dict[str, str]:
    """Liveness always succeeds while the process can answer requests."""
    return liveness_payload()


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """
    Returns a generic message instead of a stack trace, which would otherwise
    leak connection strings and file paths to API clients.

    asyncpg's connect timeout is a bare ``TimeoutError`` that SQLAlchemy lets
    pass through unwrapped, so a connectivity check belongs here too. The
    classifier verifies the traceback before treating an arbitrary timeout as a
    database incident.
    """
    if classify_database_error(exc) is not None:
        return await _database_error_handler(request, exc)

    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Please try again later."},
    )


def run_server():
    config = uvicorn.Config(
        "server:app",
        host="127.0.0.1",
        port=8000,
        loop="asyncio",
        proxy_headers=True,
        forwarded_allow_ips=settings.FORWARDED_ALLOW_IPS,
    )
    server = uvicorn.Server(config)

    if sys.platform == "win32":
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            try:
                runner.run(server.serve())
            except (KeyboardInterrupt, asyncio.CancelledError):
                pass
    else:
        try:
            server.run()
        except (KeyboardInterrupt, asyncio.CancelledError):
            pass


if __name__ == "__main__":
    run_server()
