"""Periodic housekeeping that does not belong to ingestion."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from sqlalchemy import delete, func, or_, select

from core import settings
from db import AsyncSessionLocal, AuthToken

logger = logging.getLogger(__name__)

# One pass removes at most this many rows so a first run against a large table
# cannot hold a long transaction or bloat the WAL.
AUTH_TOKEN_PURGE_BATCH_SIZE = 1000


class AuthTokenPurger:
    """Deletes used or expired ``auth_tokens`` on a timer.

    Rows are only read by ``consume_auth_token`` while ``used_at IS NULL`` and
    ``expires_at > now()``, so a deleted row can no longer authenticate
    anything. The unique live-token index is unaffected because deleted rows
    are exactly those outside the live set.
    """

    def __init__(
        self,
        *,
        session_factory=AsyncSessionLocal,
        interval_seconds: int | None = None,
        batch_size: int = AUTH_TOKEN_PURGE_BATCH_SIZE,
    ) -> None:
        self.session_factory = session_factory
        self.interval_seconds = (
            interval_seconds or settings.AUTH_TOKEN_PURGE_INTERVAL_SECONDS
        )
        self.batch_size = batch_size
        self._loop_task: asyncio.Task | None = None
        self._stopping = False

    async def start(self) -> None:
        """Runs one pass, then repeats until ``stop`` is called."""
        if self._loop_task is not None:
            return

        self._stopping = False
        try:
            await self.run_once()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Housekeeping must never prevent the API from starting. A
            # temporary database outage is already visible through readiness.
            logger.exception("Initial auth token purge failed")

        self._loop_task = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        self._stopping = True
        task = self._loop_task
        self._loop_task = None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def _run_forever(self) -> None:
        while True:
            await asyncio.sleep(self.interval_seconds)
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Auth token purge pass failed")

    async def run_once(self) -> int:
        """Deletes up to ``batch_size`` used/expired rows and returns the count."""
        if self._stopping:
            return 0

        purgeable = or_(
            AuthToken.used_at.is_not(None),
            AuthToken.expires_at < func.now(),
        )
        oldest = (
            select(AuthToken.id).where(purgeable).limit(self.batch_size)
        )
        stmt = delete(AuthToken).where(AuthToken.id.in_(oldest))

        async with self.session_factory() as db_session:
            result = await db_session.execute(stmt)
            await db_session.commit()
            removed = int(result.rowcount or 0)

        if removed:
            logger.info("Purged %d expired/used auth token(s)", removed)
        return removed
