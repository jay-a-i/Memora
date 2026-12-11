"""Checkpointer DSN construction and strict msgpack round-trip."""

from __future__ import annotations

from datetime import UTC, datetime

from langchain_core.documents import Document
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.conninfo import conninfo_to_dict

from agent.checkpointer import psycopg_dsn


def test_password_with_url_metacharacters_round_trips():
    url = (
        "postgresql+asyncpg://memora:"
        "p%40ss%2Fword%3F%23%25%20x@db.example.com:6543/memora"
    )

    info = conninfo_to_dict(psycopg_dsn(url))

    assert info["user"] == "memora"
    assert info["password"] == "p@ss/word?#% x"
    assert info["host"] == "db.example.com"
    assert info["port"] == "6543"
    assert info["dbname"] == "memora"


def test_query_options_are_preserved():
    info = conninfo_to_dict(
        psycopg_dsn(
            "postgresql+asyncpg://memora:secret@db.example.com:5432/memora"
            "?sslmode=require&application_name=checkpointer-test"
        )
    )

    assert info["sslmode"] == "require"
    assert info["application_name"] == "checkpointer-test"


def test_strict_msgpack_serializer_round_trips_agent_state():
    """None is strict in the installed langgraph-checkpoint, not allow-all."""
    serde = JsonPlusSerializer(
        allowed_json_modules=[],
        allowed_msgpack_modules=None,
    )
    state = {
        "messages": [
            HumanMessage(content="hello"),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "hybrid_search",
                        "args": {"query": "hello"},
                        "id": "call-1",
                    }
                ],
            ),
            ToolMessage(content='{"status": "ok"}', tool_call_id="call-1"),
        ],
        "documents": [
            Document(page_content="text", metadata={"document_id": "doc-1"})
        ],
        "when": datetime(2026, 1, 2, tzinfo=UTC),
    }

    type_, payload = serde.dumps_typed(state)
    restored = serde.loads_typed((type_, payload))

    assert [type(message).__name__ for message in restored["messages"]] == [
        "HumanMessage",
        "AIMessage",
        "ToolMessage",
    ]
    assert restored["messages"][0].content == "hello"
    assert restored["messages"][1].tool_calls[0]["id"] == "call-1"
    assert restored["documents"][0].metadata == {"document_id": "doc-1"}
    assert restored["when"] == state["when"]
