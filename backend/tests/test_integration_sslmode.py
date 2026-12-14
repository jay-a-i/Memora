"""The asyncpg engine opens from a URL carrying ``sslmode=prefer``.

Marked ``integration`` and skipped unless ``TEST_DATABASE_URL`` is set, like
the other real-database tests.
"""

from __future__ import annotations

import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from core.config import asyncpg_database_url

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]


async def test_engine_connects_from_a_url_with_sslmode_prefer():
    base = os.environ["TEST_DATABASE_URL"]
    separator = "&" if "?" in base else "?"
    url_with_sslmode = f"{base}{separator}sslmode=prefer"

    engine = create_async_engine(asyncpg_database_url(url_with_sslmode))
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text("SELECT 1"))
            assert result.scalar_one() == 1
    finally:
        await engine.dispose()
