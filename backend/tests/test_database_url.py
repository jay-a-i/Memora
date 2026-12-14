"""DATABASE_URL sslmode translation for the asyncpg engine.

Managed-Postgres URLs carry libpq-style ``?sslmode=require``; Alembic and
the psycopg checkpointer accept that verbatim, but asyncpg rejects the
parameter. The helper derives an asyncpg URL (``ssl=...``, no ``sslmode``)
while the original string stays untouched for the psycopg paths.
"""

from __future__ import annotations

import pytest
from sqlalchemy.engine import make_url

from core.config import asyncpg_database_url


def test_url_without_sslmode_is_unchanged():
    url = "postgresql+asyncpg://user:pass@db.example.com:5432/memora"
    assert asyncpg_database_url(url) == url


@pytest.mark.parametrize(
    ("sslmode", "expected_ssl"),
    [
        ("disable", "disable"),
        ("allow", "prefer"),
        ("prefer", "prefer"),
        ("require", "require"),
        ("verify-ca", "verify-ca"),
        ("verify-full", "verify-full"),
    ],
)
def test_sslmode_maps_to_asyncpg_ssl(sslmode, expected_ssl):
    derived = asyncpg_database_url(
        f"postgresql+asyncpg://user:pass@db.example.com:5432/memora?sslmode={sslmode}"
    )
    parsed = make_url(derived)
    assert parsed.query.get("ssl") == expected_ssl
    assert "sslmode" not in parsed.query


def test_other_query_parameters_survive_translation():
    derived = asyncpg_database_url(
        "postgresql+asyncpg://user:pass@db.example.com/memora"
        "?sslmode=require&connect_timeout=5"
    )
    parsed = make_url(derived)
    assert parsed.query["ssl"] == "require"
    assert parsed.query["connect_timeout"] == "5"
    assert parsed.host == "db.example.com"
    assert parsed.password == "pass"


def test_unknown_sslmode_is_rejected_with_a_clear_message():
    with pytest.raises(ValueError, match="sslmode"):
        asyncpg_database_url(
            "postgresql+asyncpg://user:pass@db.example.com/memora?sslmode=bogus"
        )
