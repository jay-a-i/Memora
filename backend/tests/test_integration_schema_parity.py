"""The billing objects must be identical in ``schema.sql`` and in Alembic.

The migration is authoritative, but ``db/schema.sql`` is the documented
snapshot for fresh installations, so both paths must create the same tables,
columns, constraints and indexes for the credit and payment objects.

The test builds two throwaway databases: one from ``schema.sql`` and one with
``alembic upgrade head``, then compares their catalogs.
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCHEMA_SQL = BACKEND_DIR / "db" / "schema.sql"

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]

CREDIT_TABLES = (
    "credit_accounts",
    "credit_ledger",
    "payment_orders",
    "payment_events",
)

COLUMNS_QUERY = text(
    """
    SELECT table_name, column_name, data_type, udt_name, is_nullable, is_identity
    FROM information_schema.columns
    WHERE table_schema = 'public' AND table_name = ANY(:tables)
    ORDER BY table_name, ordinal_position
    """
)

CONSTRAINTS_QUERY = text(
    """
    SELECT rel.relname AS table_name,
           con.conname AS constraint_name,
           con.contype AS constraint_type,
           pg_get_constraintdef(con.oid) AS definition
    FROM pg_constraint con
    JOIN pg_class rel ON rel.oid = con.conrelid
    JOIN pg_namespace ns ON ns.oid = rel.relnamespace
    WHERE ns.nspname = 'public' AND rel.relname = ANY(:tables)
    ORDER BY rel.relname, con.conname
    """
)

INDEXES_QUERY = text(
    """
    SELECT tablename AS table_name, indexname, indexdef
    FROM pg_indexes
    WHERE schemaname = 'public' AND tablename = ANY(:tables)
    ORDER BY tablename, indexname
    """
)


def _normalise_definition(definition: str) -> str:
    """Compare constraint and index definitions ignoring cosmetic differences.

    Alembic and hand-written SQL parenthesise the same check differently
    (``(a AND b) OR c`` vs ``a AND (b OR c)``), so parentheses and whitespace
    are removed before comparing.
    """
    without_parens = definition.replace("(", "").replace(")", "")
    without_schema = without_parens.replace("public.", "")
    return re.sub(r"\s+", " ", without_schema).strip()


def _catalog(engine) -> dict:
    tables = list(CREDIT_TABLES)
    with engine.connect() as connection:
        columns = {
            (row.table_name, row.column_name, row.data_type, row.udt_name, row.is_nullable, row.is_identity)
            for row in connection.execute(COLUMNS_QUERY, {"tables": tables})
        }
        constraints = {
            (
                row.table_name,
                row.constraint_name,
                row.constraint_type,
                _normalise_definition(row.definition),
            )
            for row in connection.execute(CONSTRAINTS_QUERY, {"tables": tables})
        }
        indexes = {
            (row.table_name, row.indexname, _normalise_definition(row.indexdef))
            for row in connection.execute(INDEXES_QUERY, {"tables": tables})
        }
    return {"columns": columns, "constraints": constraints, "indexes": indexes}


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


def _apply_schema_sql(database_url) -> None:
    engine = create_engine(database_url)
    try:
        with engine.connect() as connection:
            connection.execute(text(SCHEMA_SQL.read_text(encoding="utf-8")))
            connection.commit()
    finally:
        engine.dispose()


def _apply_alembic(database_url) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


async def test_schema_sql_and_alembic_agree_on_credit_objects():
    base_url = make_url(os.environ["TEST_DATABASE_URL"])
    # Admin/setup connections are synchronous, so replace the application's
    # async driver with psycopg instead of handing an async URL to create_engine.
    admin_url = (
        base_url.set(drivername="postgresql+psycopg", database="postgres")
        .render_as_string(hide_password=False)
    )
    suffix = uuid.uuid4().hex[:8]
    schema_db = f"memora_parity_schema_{suffix}"
    alembic_db = f"memora_parity_alembic_{suffix}"

    try:
        _create_database(admin_url, schema_db)
    except Exception as exc:  # pragma: no cover - depends on server privileges
        pytest.skip(f"cannot create a database for the parity check: {exc}")

    try:
        _create_database(admin_url, alembic_db)
        _apply_schema_sql(
            base_url.set(
                drivername="postgresql+psycopg", database=schema_db
            ).render_as_string(hide_password=False)
        )
        await asyncio.to_thread(
            _apply_alembic,
            base_url.set(drivername="postgresql+psycopg", database=alembic_db).render_as_string(
                hide_password=False
            ),
        )

        schema_engine = create_engine(
            base_url.set(drivername="postgresql+psycopg", database=schema_db).render_as_string(
                hide_password=False
            )
        )
        alembic_engine = create_engine(
            base_url.set(drivername="postgresql+psycopg", database=alembic_db).render_as_string(
                hide_password=False
            )
        )
        try:
            from_schema = _catalog(schema_engine)
            from_alembic = _catalog(alembic_engine)
        finally:
            schema_engine.dispose()
            alembic_engine.dispose()

        assert from_schema["columns"] == from_alembic["columns"]
        assert from_schema["constraints"] == from_alembic["constraints"]
        assert from_schema["indexes"] == from_alembic["indexes"]
    finally:
        _drop_database(admin_url, schema_db)
        _drop_database(admin_url, alembic_db)
