import logging

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.engine import make_url

from core import settings

logger = logging.getLogger(__name__)


def psycopg_dsn(database_url: str) -> str:
    """Build a libpq conninfo string without string surgery on the URL.

    ``make_url`` decodes percent-escaped credentials and ``make_conninfo``
    re-escapes them for libpq, so a password containing ``@ / ? # %`` or spaces
    works. Query options (for example ``sslmode``) are preserved.
    """
    url = make_url(database_url)

    values: dict[str, object] = {}
    for key, value in (
        ("dbname", url.database),
        ("user", url.username),
        ("password", url.password),
        ("host", url.host),
        ("port", url.port),
    ):
        if value is not None:
            values[key] = value

    for key, value in url.query.items():
        if isinstance(value, tuple):
            value = value[-1] if value else None
        if value is not None:
            values.setdefault(key, value)

    return make_conninfo(**values)


class CheckpointerManager:
    def __init__(self) -> None:
        self._pool: AsyncConnectionPool | None = None
        self._saver: AsyncPostgresSaver | None = None

    @property
    def saver(self) -> AsyncPostgresSaver | None:
        return self._saver

    async def start(self) -> AsyncPostgresSaver | None:
        if self._saver is not None:
            return self._saver

        pool: AsyncConnectionPool | None = None

        try:
            dsn = psycopg_dsn(settings.DATABASE_URL)

            pool = AsyncConnectionPool(
                conninfo=dsn,
                min_size=1,
                max_size=settings.CHECKPOINTER_POOL_SIZE,
                timeout=settings.CHECKPOINTER_TIMEOUT,
                open=False,
                kwargs={
                    "autocommit": True,
                    "row_factory": dict_row,
                    "application_name": f"{settings.PROJECT_NAME}-checkpointer",
                },
            )

            await pool.open(wait=True, timeout=settings.CHECKPOINTER_TIMEOUT)

            serde = JsonPlusSerializer(
                allowed_json_modules=[],
                # In the installed langgraph-checkpoint version, None means
                # "strict": only SAFE_MSGPACK_TYPES are revived. True would
                # allow every type, so it must never be used here.
                allowed_msgpack_modules=None,
            )

            saver = AsyncPostgresSaver(conn=pool, serde=serde)
            await saver.setup()

            self._pool = pool
            self._saver = saver
            return saver

        except Exception:
            logger.exception("Failed to initialize the LangGraph Postgres checkpointer.")

            if pool is not None:
                try:
                    await pool.close()
                except Exception:
                    logger.exception("Failed to close the checkpointer pool.")

            self._pool = None
            self._saver = None

        return None

    async def stop(self) -> None:
        """Closes the pool. Safe to call when startup failed or never ran."""
        if self._pool is not None:
            try:
                await self._pool.close()
            except Exception:
                logger.warning("Error closing the checkpointer pool.", exc_info=True)
            self._pool = None
        self._saver = None


checkpointer_manager = CheckpointerManager()
