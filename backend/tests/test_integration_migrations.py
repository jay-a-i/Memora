"""Expensive migration checks against disposable PostgreSQL databases.

The parity test compares catalogs; this module exercises a real upgrade and
downgrade across ``0004_payments`` on a database that already contains
``0003_credits`` rows. Marked ``integration`` and skipped unless
``TEST_DATABASE_URL`` is set.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

BACKEND_DIR = Path(__file__).resolve().parents[1]

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]


def _alembic(database_url: str, action: str, revision: str) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    sync_url = make_url(database_url).set(drivername="postgresql+psycopg")
    config.set_main_option("sqlalchemy.url", sync_url.render_as_string(hide_password=False))
    getattr(command, action)(config, revision)


def _create_database(admin_url, name: str) -> None:
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'CREATE DATABASE "{name}"'))
    finally:
        engine.dispose()


def _drop_database(admin_url, name: str) -> None:
    engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    finally:
        engine.dispose()


async def test_0004_upgrades_and_downgrades_cleanly_with_0003_data():
    base_url = make_url(os.environ["TEST_DATABASE_URL"])
    admin_url = (
        base_url.set(drivername="postgresql+psycopg", database="postgres")
        .render_as_string(hide_password=False)
    )
    db_name = f"memora_migration_{uuid.uuid4().hex[:8]}"
    db_url = base_url.set(database=db_name).render_as_string(hide_password=False)

    try:
        _create_database(admin_url, db_name)
    except Exception as exc:  # pragma: no cover - depends on server privileges
        pytest.skip(f"cannot create a database for the migration check: {exc}")

    sync_url = base_url.set(
        drivername="postgresql+psycopg", database=db_name
    ).render_as_string(hide_password=False)
    engine = create_engine(sync_url)
    try:
        await asyncio.to_thread(_alembic, db_url, "upgrade", "0003_credits")

        with engine.begin() as connection:
            user_id = connection.execute(
                text(
                    "INSERT INTO users (username, email, hashed_password, role) "
                    "VALUES ('legacy', 'legacy@example.com', 'hashed', 'user') "
                    "RETURNING id"
                )
            ).scalar_one()
            connection.execute(
                text(
                    "INSERT INTO credit_accounts (user_id, balance) "
                    "VALUES (:user_id, 2650)"
                ),
                {"user_id": user_id},
            )
            connection.execute(
                text(
                    "INSERT INTO credit_ledger "
                    "(user_id, kind, amount, balance_after, ref, meta) VALUES "
                    "(:user_id, 'grant', 1000, 1000, 'legacy-grant', '{}'::jsonb), "
                    "(:user_id, 'purchase', 2000, 3000, 'legacy-purchase', '{}'::jsonb), "
                    "(:user_id, 'usage', -500, 2500, 'legacy-usage', '{}'::jsonb), "
                    "(:user_id, 'refund', 100, 2600, 'legacy-refund', '{}'::jsonb), "
                    "(:user_id, 'adjustment', 50, 2650, 'legacy-adjustment', '{}'::jsonb)"
                ),
                {"user_id": user_id},
            )

        await asyncio.to_thread(_alembic, db_url, "upgrade", "0004_payments")

        with engine.begin() as connection:
            balance_sum = connection.execute(
                text(
                    "SELECT COALESCE(SUM(amount), 0) FROM credit_ledger "
                    "WHERE user_id = :user_id"
                ),
                {"user_id": user_id},
            ).scalar_one()
            balance = connection.execute(
                text("SELECT balance FROM credit_accounts WHERE user_id = :user_id"),
                {"user_id": user_id},
            ).scalar_one()
            assert balance_sum == balance == 2650

            # The new kind is accepted only with a non-positive amount.
            connection.execute(
                text(
                    "INSERT INTO credit_ledger "
                    "(user_id, kind, amount, balance_after, ref) "
                    "VALUES (:user_id, 'reversal', -100, 2550, 'legacy-reversal')"
                ),
                {"user_id": user_id},
            )
            connection.execute(
                text(
                    "UPDATE credit_accounts SET balance = 2550 WHERE user_id = :user_id"
                ),
                {"user_id": user_id},
            )
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        text(
                            "INSERT INTO credit_ledger "
                            "(user_id, kind, amount, balance_after, ref) "
                            "VALUES (:user_id, 'reversal', 10, 2560, 'bad-reversal')"
                        ),
                        {"user_id": user_id},
                    )

            order_id = connection.execute(
                text(
                    "INSERT INTO payment_orders "
                    "(user_id, provider, provider_order_id, pack_id, amount_paise, "
                    "credit_units, status) "
                    "VALUES (:user_id, 'razorpay', 'order_legacy', 'starter', "
                    "10000, 100000, 'created') RETURNING id"
                ),
                {"user_id": user_id},
            ).scalar_one()
            assert order_id is not None
            connection.execute(
                text(
                    "INSERT INTO payment_events (provider, event_id, event_type) "
                    "VALUES ('razorpay', 'evt_legacy', 'payment.captured')"
                )
            )

        # Downgrade fails loudly while a reversal row exists rather than
        # silently deleting ledger history.
        with pytest.raises(Exception):
            await asyncio.to_thread(_alembic, db_url, "downgrade", "0003_credits")

        with engine.begin() as connection:
            connection.execute(
                text(
                    "DELETE FROM credit_ledger WHERE kind = 'reversal' "
                    "AND user_id = :user_id"
                ),
                {"user_id": user_id},
            )

        await asyncio.to_thread(_alembic, db_url, "downgrade", "0003_credits")

        with engine.begin() as connection:
            remaining_kinds = connection.execute(
                text(
                    "SELECT kind FROM credit_ledger WHERE user_id = :user_id "
                    "ORDER BY id"
                ),
                {"user_id": user_id},
            ).scalars().all()
            assert remaining_kinds == [
                "grant",
                "purchase",
                "usage",
                "refund",
                "adjustment",
            ]
            tables = connection.execute(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = 'public' "
                    "AND tablename IN ('payment_orders', 'payment_events')"
                )
            ).scalars().all()
            assert tables == []
            with pytest.raises(IntegrityError):
                with connection.begin_nested():
                    connection.execute(
                        text(
                            "INSERT INTO credit_ledger "
                            "(user_id, kind, amount, balance_after, ref) "
                            "VALUES (:user_id, 'reversal', -10, 2650, 'bad-after-downgrade')"
                        ),
                        {"user_id": user_id},
                    )

        # And the migration re-applies cleanly afterwards.
        await asyncio.to_thread(_alembic, db_url, "upgrade", "head")
        with engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM payment_orders")
            ).scalar_one() == 0
    finally:
        engine.dispose()
        _drop_database(admin_url, db_name)
