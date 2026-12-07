"""Tests for RAG user isolation in hybrid_search tool."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from tools.hybrid_search import execute_hybrid_search


@pytest.mark.asyncio
async def test_hybrid_search_user_isolation():
    """Hybrid search restricts results to the requesting user."""
    mock_db = AsyncMock()
    mock_result = AsyncMock()
    mock_result.mappings.return_value.all.return_value = []
    mock_db.execute.return_value = mock_result

    with patch("tools.hybrid_search.embed_query", new_callable=AsyncMock) as mock_embed:
        mock_embed.return_value = [0.1, 0.2, 0.3]

        await execute_hybrid_search(
            query="test query",
            db_session=mock_db,
            user_id="123e4567-e89b-12d3-a456-426614174000",
        )

    # Verify embed_query was called with the query
    mock_embed.assert_called_once_with("test query")

    # Verify db.execute was called with the hybrid SQL and parameters
    mock_db.execute.assert_called_once()
    call_args = mock_db.execute.call_args
    assert call_args[0][0].text is not None  # HYBRID_SEARCH_SQL text
    params = call_args[0][1]
    assert params["user_id"] == "123e4567-e89b-12d3-a456-426614174000"
    assert params["query"] == "test query"
    assert "vector" in params
    # Ensure candidates and top_k are passed
    assert params["candidates"] == 20
    assert params["top_k"] == 5

    # Verify that the SQL includes user_id filter (by checking the placeholders are used)
    # The SQL string contains placeholders like :user_id, which are replaced via params.
    # We cannot directly inspect the SQL after formatting, but we trust that the prepared
    # statement uses the provided params.


def test_hybrid_search_missing_user_id_error():
    """Hybrid search returns error when user_id is missing."""
    mock_db = AsyncMock()
    result = execute_hybrid_search(
        query="test",
        db_session=mock_db,
        user_id=None,
    )
    assert result == [{"error": "User context missing. Cannot perform search."}]
    # Ensure db.execute was not called because early return
    mock_db.execute.assert_not_called()


def test_hybrid_search_missing_db_session_error():
    """Hybrid search returns error when db_session is missing."""
    result = execute_hybrid_search(query="test", db_session=None)
    assert result == [{"error": "Database session missing. Cannot perform search."}]


def test_hybrid_search_empty_query_error():
    """Hybrid search returns error for empty query."""
    mock_db = AsyncMock()
    result = execute_hybrid_search(
        query="",
        db_session=mock_db,
        user_id="user-1",
    )
    assert result == [{"error": "Search query was empty."}]
    mock_db.execute.assert_not_called()


@pytest.mark.asyncio
async def test_hybrid_search_exception_handling():
    """Hybrid search catches exceptions and returns error message."""
    mock_db = AsyncMock()
    mock_db.execute.side_effect = Exception("DB connection failed")

    with patch("tools.hybrid_search.embed_query", new_callable=AsyncMock) as mock_embed:
        mock_embed.return_value = [0.1, 0.2, 0.3]

        result = await execute_hybrid_search(
            query="test",
            db_session=mock_db,
            user_id="user-1",
        )

    # Should return an error dict
    assert isinstance(result, list)
    assert "error" in result[0]
    assert "Hybrid search failed" in result[0]["error"]


def test_hybrid_search_sql_contains_user_id_filter():
    """Inspect HYBRID_SEARCH_SQL to ensure user_id filter present."""
    from tools.hybrid_search import HYBRID_SEARCH_SQL

    sql_text = str(HYBRID_SEARCH_SQL.text).lower()
    # Both CTEs should have 'user_id' filter
    assert (
        "d.user_id = cast(:user_id as uuid)" in sql_text
        or "d.user_id = cast(:user_id as uuid)" in sql_text.lower()
    )
    # Specifically we can assert the pattern includes :user_id placeholder
    assert ":user_id" in HYBRID_SEARCH_SQL.text
