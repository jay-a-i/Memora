"""Ledger behaviour that only real PostgreSQL can prove.

Covers idempotency, clamping, concurrent settles and the balance/ledger
invariant. Marked ``integration`` and skipped unless ``TEST_DATABASE_URL`` is
set, like the other real-database tests.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncGenerator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from services.credits import ensure_account, get_balance, grant, settle_usage

BACKEND_DIR = Path(__file__).resolve().parents[1]

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture(scope="session")
async def test_engine(database_url: str):
    engine = create_async_engine(database_url, echo=False, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def alembic_upgrade(database_url: str) -> AsyncGenerator[None, None]:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    sync_url = make_url(database_url).set(drivername="postgresql+psycopg")
    config.set_main_option("sqlalchemy.url", sync_url.render_as_string(hide_password=False))

    await asyncio.to_thread(command.upgrade, config, "head")
    yield


@pytest.fixture(scope="session")
def session_factory(test_engine, alembic_upgrade) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_database(test_engine, alembic_upgrade) -> AsyncGenerator[None, None]:
    async with test_engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE credit_ledger, credit_accounts, chat_messages, "
                "chat_sessions, document_chunks, documents, auth_tokens, "
                "user_sessions, users RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture
async def db_session(clean_database, session_factory) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
        await session.rollback()


async def create_user(db: AsyncSession, suffix: str = "a") -> uuid.UUID:
    result = await db.execute(
        text(
            """
            INSERT INTO users (username, email, hashed_password, role)
            VALUES (:username, :email, 'hashed', 'user')
            RETURNING id
            """
        ),
        {"username": f"user-{suffix}", "email": f"user-{suffix}@example.com"},
    )
    await db.commit()
    return result.scalar_one()


async def ledger_sum(db: AsyncSession, user_id: uuid.UUID) -> int:
    result = await db.execute(
        text("SELECT COALESCE(SUM(amount), 0) FROM credit_ledger WHERE user_id = :user_id"),
        {"user_id": user_id},
    )
    return int(result.scalar_one())


async def test_ensure_account_creates_a_zero_balance(db_session):
    user_id = await create_user(db_session)

    await ensure_account(db_session, user_id)

    assert await get_balance(db_session, user_id) == 0
    rows = await db_session.execute(
        text("SELECT count(*) FROM credit_accounts WHERE user_id = :user_id"),
        {"user_id": user_id},
    )
    assert rows.scalar_one() == 1


async def test_grant_is_idempotent_on_kind_and_ref(db_session):
    user_id = await create_user(db_session)

    first = await grant(db_session, user_id, 1000, "grant", "signup:test")
    second = await grant(db_session, user_id, 1000, "grant", "signup:test")

    assert first.id == second.id
    assert await get_balance(db_session, user_id) == 1000
    rows = await db_session.execute(
        text("SELECT count(*) FROM credit_ledger WHERE user_id = :user_id"),
        {"user_id": user_id},
    )
    assert rows.scalar_one() == 1


async def test_settle_clamps_at_zero_and_never_goes_negative(db_session):
    user_id = await create_user(db_session)
    await grant(db_session, user_id, 500, "grant", "seed")

    charged = await settle_usage(db_session, user_id, 900, "turn-over-budget")

    assert charged == 500
    assert await get_balance(db_session, user_id) == 0
    row = (
        await db_session.execute(
            text(
                "SELECT amount, balance_after FROM credit_ledger "
                "WHERE user_id = :user_id AND kind = 'usage'"
            ),
            {"user_id": user_id},
        )
    ).one()
    assert (row.amount, row.balance_after) == (-500, 0)


async def test_a_duplicate_settle_charges_once(db_session):
    user_id = await create_user(db_session)
    await grant(db_session, user_id, 1000, "grant", "seed")

    assert await settle_usage(db_session, user_id, 150, "same-turn") == 150
    assert await settle_usage(db_session, user_id, 150, "same-turn") == 150

    assert await get_balance(db_session, user_id) == 850
    rows = await db_session.execute(
        text(
            "SELECT count(*) FROM credit_ledger "
            "WHERE user_id = :user_id AND kind = 'usage'"
        ),
        {"user_id": user_id},
    )
    assert rows.scalar_one() == 1


async def test_a_zero_settle_writes_no_row(db_session):
    user_id = await create_user(db_session)
    await grant(db_session, user_id, 1000, "grant", "seed")

    assert await settle_usage(db_session, user_id, 0, "free-turn") == 0
    assert await ledger_sum(db_session, user_id) == 1000


async def test_concurrent_settles_serialise_on_the_account_lock(db_session, session_factory):
    user_id = await create_user(db_session)
    await grant(db_session, user_id, 1000, "grant", "seed")

    async def charge(ref: str) -> int:
        async with session_factory() as session:
            return await settle_usage(session, user_id, 600, ref)

    charged = await asyncio.gather(charge("turn-1"), charge("turn-2"), charge("turn-3"))

    assert sum(charged) == 1000
    assert await get_balance(db_session, user_id) == 0
    assert await ledger_sum(db_session, user_id) == 0


async def test_concurrent_duplicate_settles_charge_once(db_session, session_factory):
    user_id = await create_user(db_session)
    await grant(db_session, user_id, 1000, "grant", "seed")

    async def charge() -> int:
        async with session_factory() as session:
            return await settle_usage(session, user_id, 400, "same-turn")

    results = await asyncio.gather(charge(), charge())

    assert results == [400, 400]
    assert await get_balance(db_session, user_id) == 600
    rows = await db_session.execute(
        text(
            "SELECT count(*) FROM credit_ledger "
            "WHERE user_id = :user_id AND kind = 'usage'"
        ),
        {"user_id": user_id},
    )
    assert rows.scalar_one() == 1


async def test_the_ledger_sum_matches_the_balance_after_a_mixed_sequence(db_session):
    user_id = await create_user(db_session)

    await grant(db_session, user_id, 2000, "grant", "signup")
    await grant(db_session, user_id, 500, "adjustment", "support-1")
    await settle_usage(db_session, user_id, 120, "turn-1")
    await settle_usage(db_session, user_id, 900, "turn-2")
    await grant(db_session, user_id, 100, "refund", "refund-1")

    balance = await get_balance(db_session, user_id)
    assert balance == 2000 + 500 - 120 - 900 + 100
    assert await ledger_sum(db_session, user_id) == balance
