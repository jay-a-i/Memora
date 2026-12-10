"""Startup checks for the pgvector column width."""

from __future__ import annotations

import pytest

import db.database as database
from core import settings
from tests.support import FakeDB, FakeResult


class Factory:
    def __init__(self, session: FakeDB) -> None:
        self.session = session

    def __call__(self) -> Factory:
        return self

    async def __aenter__(self) -> FakeDB:
        return self.session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


def use_column(monkeypatch, column_type: str | None) -> None:
    rows = [] if column_type is None else [column_type]
    db = FakeDB(lambda statement: FakeResult(rows))
    monkeypatch.setattr(database, "AsyncSessionLocal", Factory(db))


async def test_matching_vector_width_is_accepted(monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 1536)
    use_column(monkeypatch, "vector(1536)")

    await database.verify_embedding_dimensions()


async def test_width_mismatch_fails_with_both_values(monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 1024)
    use_column(monkeypatch, "vector(1536)")

    with pytest.raises(RuntimeError) as raised:
        await database.verify_embedding_dimensions()

    message = str(raised.value)
    assert "1024" in message
    assert "vector(1536)" in message
    assert "EMBEDDING_DIMENSIONS" in message


async def test_missing_column_points_at_migrations(monkeypatch):
    use_column(monkeypatch, None)

    with pytest.raises(RuntimeError) as raised:
        await database.verify_embedding_dimensions()

    assert "alembic upgrade head" in str(raised.value)


async def test_unbounded_vector_type_is_rejected(monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 1536)
    use_column(monkeypatch, "vector")

    with pytest.raises(RuntimeError) as raised:
        await database.verify_embedding_dimensions()

    assert "vector(<dimensions>)" in str(raised.value)
