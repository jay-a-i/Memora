"""Behavioural tests for user isolation in the RAG tools."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.exc import SQLAlchemyError

from tools.doc_inspector import INSPECT_SQL
from tools.hybrid_search import HYBRID_SEARCH_SQL, execute_hybrid_search
from tools.metadata_filter import COUNT_DOCUMENTS_SQL, FILTER_SQL


class FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def mappings(self) -> "FakeResult":
        return self

    def all(self) -> list:
        return list(self._rows)

    def scalar_one(self):
        return self._rows[0]


class FakeSearchDB:
    """Returns only the rows owned by the user id supplied to the query."""

    def __init__(self, rows_by_user: dict[str, list[dict]]) -> None:
        self.rows_by_user = rows_by_user
        self.calls: list[tuple[str, dict]] = []

    async def execute(self, statement, params):
        sql = str(statement)
        self.calls.append((sql, params))

        # The query itself must carry the ownership predicate. A tool that
        # merely accepts a user_id argument but forgets the SQL filter fails
        # here instead of silently returning another user's rows.
        assert "d.user_id = CAST(:user_id AS UUID)" in sql

        return FakeResult(self.rows_by_user.get(params["user_id"], []))


def _row(document_id: str, filename: str, chunk: int, content: str) -> dict:
    return {
        "document_id": document_id,
        "source": filename,
        "chunk_index": chunk,
        "content": content,
        "rrf_score": 0.5,
    }


@pytest.mark.asyncio
async def test_hybrid_search_returns_only_the_requesting_users_rows():
    user_a = "123e4567-e89b-12d3-a456-426614174000"
    user_b = "223e4567-e89b-12d3-a456-426614174000"
    db = FakeSearchDB(
        {
            user_a: [_row("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", "a.pdf", 0, "A only")],
            user_b: [_row("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb", "b.pdf", 0, "B only")],
        }
    )

    with patch("tools.hybrid_search.embed_query", new_callable=AsyncMock) as mock_embed:
        mock_embed.return_value = [0.1, 0.2, 0.3]

        result = await execute_hybrid_search(
            query="test query",
            db_session=db,
            user_id=user_a,
        )

    assert result["status"] == "ok"
    assert [item["source"] for item in result["data"]] == ["a.pdf"]
    assert result["data"][0]["content"] == "A only"

    mock_embed.assert_awaited_once_with("test query")
    assert len(db.calls) == 1
    sql, params = db.calls[0]
    assert params["user_id"] == user_a
    assert params["query"] == "test query"
    assert params["candidates"] == 20
    assert params["top_k"] == 5
    assert "d.user_id = CAST(:user_id AS UUID)" in sql


@pytest.mark.asyncio
async def test_hybrid_search_missing_user_id_is_an_error_envelope():
    mock_db = AsyncMock()

    result = await execute_hybrid_search(query="test", db_session=mock_db, user_id=None)

    assert result["status"] == "error"
    assert result["tool"] == "hybrid_search"
    mock_db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_search_missing_db_session_is_an_error_envelope():
    result = await execute_hybrid_search(query="test", db_session=None)

    assert result["status"] == "error"
    assert result["tool"] == "hybrid_search"


@pytest.mark.asyncio
async def test_hybrid_search_empty_query_is_an_error_envelope():
    mock_db = AsyncMock()

    result = await execute_hybrid_search(query="", db_session=mock_db, user_id="user-1")

    assert result["status"] == "error"
    mock_db.execute.assert_not_called()


class EmptySearchDB:
    async def execute(self, statement, params):
        return FakeResult([])


@pytest.mark.asyncio
async def test_hybrid_search_empty_result_is_an_empty_envelope():
    with patch("tools.hybrid_search.embed_query", new_callable=AsyncMock) as mock_embed:
        mock_embed.return_value = [0.1, 0.2, 0.3]

        result = await execute_hybrid_search(
            query="test",
            db_session=EmptySearchDB(),
            user_id="123e4567-e89b-12d3-a456-426614174000",
        )

    assert result["status"] == "empty"
    assert result["reason"] == "no_matches"


@pytest.mark.asyncio
async def test_hybrid_search_database_error_propagates():
    """A failed transaction must reach the executor, which owns rollback."""
    mock_db = AsyncMock()
    mock_db.execute.side_effect = SQLAlchemyError("DB connection failed")

    with patch("tools.hybrid_search.embed_query", new_callable=AsyncMock) as mock_embed:
        mock_embed.return_value = [0.1, 0.2, 0.3]

        with pytest.raises(SQLAlchemyError):
            await execute_hybrid_search(
                query="test",
                db_session=mock_db,
                user_id="123e4567-e89b-12d3-a456-426614174000",
            )


def test_hybrid_search_sql_scopes_both_ctes_to_the_user():
    sql_text = str(HYBRID_SEARCH_SQL.text).lower()
    assert sql_text.count("d.user_id = cast(:user_id as uuid)") == 2


def test_metadata_filter_sql_scopes_both_queries_to_the_user():
    assert "d.user_id = CAST(:user_id AS UUID)" in FILTER_SQL.text
    assert "user_id = CAST(:user_id AS UUID)" in COUNT_DOCUMENTS_SQL.text


def test_doc_inspector_sql_scopes_to_the_user():
    assert "d.user_id     = CAST(:user_id AS UUID)" in INSPECT_SQL.text
