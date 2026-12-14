"""Race tests for the per-user upload quotas against real PostgreSQL.

The advisory lock that protects the final count-and-insert is only observable
with concurrent transactions, so these tests are integration tests.
"""

from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace

import pytest
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import text

from core import settings
from tests.test_integration import (  # noqa: F401 - imported pytest fixtures
    alembic_upgrade,
    clean_database,
    create_user,
    database_url,
    db_session,
    session_factory,
    test_engine,
)

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]


class BarrierUpload:
    """An upload whose first read waits until every concurrent request arrives.

    FastAPI parses the request body before the endpoint runs, but calling the
    endpoint directly bypasses that. Waiting here means every request has
    completed the preflight quota checks before any of them writes a row, which
    is exactly the window the advisory lock must close.
    """

    def __init__(self, barrier: asyncio.Barrier, filename: str = "report.txt") -> None:
        self.filename = filename
        self.barrier = barrier
        self._waited = False

    async def read(self, _size: int) -> bytes:
        if not self._waited:
            self._waited = True
            await self.barrier.wait()
            return b"upload body"
        return b""


async def _upload_one(session_factory, user, barrier):
    from api.v1.endpoints.documents import upload_document

    async with session_factory() as db:
        return await upload_document(
            background_tasks=BackgroundTasks(),
            file=BarrierUpload(barrier),
            current_user=user,
            db=db,
        )


async def _fund_user(session_factory, user_id) -> None:
    """Give the user a balance above MIN_CREDIT_UNITS_TO_UPLOAD.

    Uploads are credit-gated, so a fresh user with no credit account reads
    as zero balance and every upload is a 402 before quota checks run.
    """
    from services.credits import grant

    async with session_factory() as db:
        await grant(
            db, user_id, 1_000_000, "grant", f"test-upload-quota-grant:{user_id}"
        )


async def _run_parallel_uploads(session_factory, user_id, count):
    barrier = asyncio.Barrier(count)
    user = SimpleNamespace(id=user_id)
    return await asyncio.gather(
        *(_upload_one(session_factory, user, barrier) for _ in range(count)),
        return_exceptions=True,
    )


def _assert_quota_rejection(result) -> None:
    assert isinstance(result, HTTPException)
    assert result.status_code == 409


async def _counts(session_factory, user_id) -> tuple[int, int]:
    async with session_factory() as db:
        total = (
            await db.execute(
                text("SELECT COUNT(*) FROM documents WHERE user_id = :user_id"),
                {"user_id": user_id},
            )
        ).scalar_one()
        processing = (
            await db.execute(
                text(
                    "SELECT COUNT(*) FROM documents "
                    "WHERE user_id = :user_id AND status = 'PROCESSING'"
                ),
                {"user_id": user_id},
            )
        ).scalar_one()
    return total, processing


async def test_parallel_uploads_never_exceed_the_document_cap(
    db_session, session_factory, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "MAX_DOCUMENTS_PER_USER", 3)
    monkeypatch.setattr(settings, "MAX_CONCURRENT_INGESTIONS_PER_USER", 100)

    user_id = await create_user(db_session)
    await _fund_user(session_factory, user_id)
    results = await _run_parallel_uploads(session_factory, user_id, 6)

    successes = [result for result in results if not isinstance(result, BaseException)]
    rejections = [result for result in results if isinstance(result, BaseException)]

    assert len(successes) == 3
    assert len(rejections) == 3
    for result in rejections:
        _assert_quota_rejection(result)

    total, processing = await _counts(session_factory, user_id)
    assert total == 3
    assert processing == 3
    # Successful uploads keep their source for ingestion; rejected requests
    # must not leave a spooled file behind.
    assert len(list(tmp_path.iterdir())) == 3


async def test_parallel_uploads_never_exceed_the_concurrent_ingestion_cap(
    db_session, session_factory, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "MAX_DOCUMENTS_PER_USER", 100)
    monkeypatch.setattr(settings, "MAX_CONCURRENT_INGESTIONS_PER_USER", 2)

    user_id = await create_user(db_session)
    await _fund_user(session_factory, user_id)
    results = await _run_parallel_uploads(session_factory, user_id, 6)

    successes = [result for result in results if not isinstance(result, BaseException)]
    rejections = [result for result in results if isinstance(result, BaseException)]

    assert len(successes) == 2
    assert len(rejections) == 4
    for result in rejections:
        _assert_quota_rejection(result)

    total, processing = await _counts(session_factory, user_id)
    assert total == 2
    assert processing == 2
    assert len(list(tmp_path.iterdir())) == 2
