import logging
import re
from collections.abc import AsyncGenerator

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from core import asyncpg_database_url, classify_database_error, settings

logger = logging.getLogger(__name__)


# The API engine speaks asyncpg, which rejects libpq's sslmode parameter;
# derive its URL (ssl=...) from DATABASE_URL. Alembic and the psycopg
# checkpointer keep using settings.DATABASE_URL verbatim.
engine = create_async_engine(
    asyncpg_database_url(settings.DATABASE_URL),
    echo=settings.DB_ECHO,
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
    pool_timeout=settings.DB_POOL_TIMEOUT,
    pool_pre_ping=settings.DB_POOL_PRE_PING,
    pool_recycle=settings.DB_POOL_RECYCLE,
    connect_args={
        # asyncpg's own connect timeout (default 60s). A DNS or TCP stall
        # should surface quickly instead of hanging a request for a minute.
        "timeout": settings.DB_CONNECT_TIMEOUT,
        "server_settings": {"application_name": f"{settings.PROJECT_NAME}-api"},
    },
)


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
    autoflush=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """
    Yields an active database session per request.

    Endpoints commit their own writes *before* returning. This dependency does
    not commit: on this FastAPI version the yield-dependency teardown runs
    after the response has been sent, so a failed teardown commit would be
    logged while the client had already received a success status. Keeping
    commit out of teardown makes a forgotten commit visible to tests instead.

    Rollback and close are still performed on the way out. Cleanup is best
    effort: a rollback or close that fails while the database is already
    unreachable must not replace the original exception, because that is what
    lets the app-level handler classify the real outage.
    """
    async with AsyncSessionLocal() as session:
        try:
            yield session
        except Exception:
            try:
                await session.rollback()
            except Exception:
                logger.warning("Database rollback failed during request cleanup", exc_info=True)
            raise
        finally:
            try:
                await session.close()
            except Exception:
                logger.warning("Database session close failed during request cleanup", exc_info=True)


_EMBEDDING_COLUMN_SQL = text(
    """
    SELECT format_type(a.atttypid, a.atttypmod)
    FROM pg_attribute AS a
    WHERE a.attrelid = to_regclass('public.document_chunks')
      AND a.attname = 'embedding'
      AND NOT a.attisdropped
    """
)


async def verify_embedding_dimensions() -> None:
    """Fail startup when the database vector width disagrees with settings.

    pgvector bakes the width into the column type. A model configured for a
    different width would otherwise insert rows and fail later with an opaque
    database error. The returned type is parsed rather than compared as text so
    a future ``vector(1536)`` spelling difference cannot hide a real mismatch.
    """
    async with AsyncSessionLocal() as session:
        actual = (await session.execute(_EMBEDDING_COLUMN_SQL)).scalar_one_or_none()

    if actual is None:
        raise RuntimeError(
            "document_chunks.embedding was not found. Apply database migrations "
            "with 'alembic upgrade head' before starting the API."
        )

    match = re.fullmatch(r"vector\((\d+)\)", str(actual))
    if match is None:
        raise RuntimeError(
            "document_chunks.embedding must be declared as vector(<dimensions>); "
            f"found {actual!r}. Apply database migrations with 'alembic upgrade head'."
        )

    database_dimensions = int(match.group(1))
    if database_dimensions != settings.EMBEDDING_DIMENSIONS:
        raise RuntimeError(
            "EMBEDDING_DIMENSIONS does not match the database column: "
            f"settings={settings.EMBEDDING_DIMENSIONS}, "
            f"document_chunks.embedding=vector({database_dimensions}). "
            "Set EMBEDDING_DIMENSIONS to the model width and recreate the "
            "embedding index in a migration if the model changed."
        )


async def check_db_health(session: AsyncSession | None = None) -> dict[str, str]:
    """Pings the database with ``SELECT 1``.

    The returned ``reason`` is a stable category (for example
    ``dns_resolution_timeout``) rather than driver text, so readiness logging
    and monitoring can distinguish DNS, TCP, pool and authentication failures
    without exposing a hostname or DSN.
    """
    stmt = text("SELECT 1")
    try:
        if session:
            await session.execute(stmt)
        else:
            async with AsyncSessionLocal() as db:
                await db.execute(stmt)
        return {"status": "healthy", "database": "connected"}
    except Exception as e:
        category = classify_database_error(e)
        logger.warning(
            "Database readiness check failed: %s",
            category or type(e).__name__,
        )
        result = {
            "status": "unhealthy",
            "database": "disconnected",
            # Only the stable category is exposed. Driver/provider text stays
            # in the log above and never reaches a health response.
            "reason": category or "database_unavailable",
        }
        return result
