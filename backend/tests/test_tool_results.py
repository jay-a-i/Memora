"""Tests for structured tool results, rollback ownership and source events."""

from __future__ import annotations

import json
import uuid
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.exc import SQLAlchemyError

from agent._loop import tool_executor
from agent.state import AgentContext
from tools.metadata_filter import execute_metadata_filter
from tools.results import ok
from tools.web_search import execute_web_search


class FakeResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def mappings(self) -> "FakeResult":
        return self

    def all(self) -> list:
        return list(self._rows)

    def scalar_one(self):
        return self._rows[0]


class MetadataDB:
    def __init__(self, rows: list[dict], total: int) -> None:
        self.rows = rows
        self.total = total
        self.calls: list[tuple[str, dict]] = []

    async def execute(self, statement, params):
        sql = str(statement)
        self.calls.append((sql, params))
        if "count(*)" in sql.lower():
            return FakeResult([self.total])
        return FakeResult(self.rows)


class FailingDB:
    def __init__(self) -> None:
        self.rollbacks = 0
        self.commits = 0

    async def execute(self, statement, params=None):
        raise SQLAlchemyError("database unavailable")

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def commit(self) -> None:
        self.commits += 1


class FakeRuntime:
    def __init__(self, context: AgentContext, events: list[dict]) -> None:
        self.context = context
        self.stream_writer = events.append


def _tool_state(name: str, args: dict, call_id: str = "call-1") -> dict:
    return {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[{"name": name, "args": args, "id": call_id}],
            )
        ]
    }


@pytest.mark.asyncio
async def test_metadata_filter_distinguishes_no_documents_from_no_matches():
    user_id = "123e4567-e89b-12d3-a456-426614174000"

    no_documents = MetadataDB(rows=[], total=0)
    result = await execute_metadata_filter(db_session=no_documents, user_id=user_id)
    assert result["status"] == "empty"
    assert result["reason"] == "no_documents"

    no_matches = MetadataDB(rows=[], total=3)
    result = await execute_metadata_filter(
        db_session=no_matches,
        user_id=user_id,
        filename_contains="missing",
    )
    assert result["status"] == "empty"
    assert result["reason"] == "no_matches"

    # Both queries are scoped to the same user.
    assert all(params["user_id"] == user_id for _, params in no_matches.calls)


@pytest.mark.asyncio
async def test_metadata_filter_returns_document_details():
    user_id = "123e4567-e89b-12d3-a456-426614174000"
    db = MetadataDB(
        rows=[
            {
                "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                "filename": "report.pdf",
                "file_type": "pdf",
                "status": "COMPLETED",
                "error_message": None,
                "chunk_count": 12,
            }
        ],
        total=1,
    )

    result = await execute_metadata_filter(db_session=db, user_id=user_id)

    assert result["status"] == "ok"
    assert result["data"][0]["filename"] == "report.pdf"
    assert result["data"][0]["chunk_count"] == 12


@pytest.mark.asyncio
async def test_metadata_filter_database_error_propagates():
    db = FailingDB()

    with pytest.raises(SQLAlchemyError):
        await execute_metadata_filter(
            db_session=db,
            user_id="123e4567-e89b-12d3-a456-426614174000",
        )


@pytest.mark.asyncio
async def test_metadata_filter_rejects_invalid_status_without_querying():
    db = MetadataDB(rows=[], total=0)

    result = await execute_metadata_filter(
        db_session=db,
        user_id="123e4567-e89b-12d3-a456-426614174000",
        status="NOT_A_STATUS",
    )

    assert result["status"] == "error"
    assert db.calls == []


@pytest.mark.asyncio
async def test_web_search_keeps_only_valid_http_urls(monkeypatch):
    class FakeTavily:
        def search(self, **kwargs):
            return {
                "results": [
                    {
                        "title": "Valid",
                        "url": "https://example.com/page",
                        "content": "valid content",
                    },
                    {
                        "title": "Unsafe",
                        "url": "javascript:alert(1)",
                        "content": "unsafe content",
                    },
                    {
                        "title": "Credentials",
                        "url": "https://user:pass@example.com/private",
                        "content": "credentialed content",
                    },
                ]
            }

    monkeypatch.setattr("tools.web_search.tavily_client", FakeTavily())

    result = await execute_web_search("test query")

    assert result["status"] == "ok"
    assert len(result["data"]) == 1
    assert result["data"][0]["url"] == "https://example.com/page"


@pytest.mark.asyncio
async def test_web_search_unavailable_is_an_error_not_an_empty_result(monkeypatch):
    monkeypatch.setattr("tools.web_search.tavily_client", None)

    result = await execute_web_search("test query")

    assert result["status"] == "error"
    assert result["tool"] == "web_search"


@pytest.mark.asyncio
async def test_web_search_no_results_is_an_empty_result(monkeypatch):
    class FakeTavily:
        def search(self, **kwargs):
            return {"results": []}

    monkeypatch.setattr("tools.web_search.tavily_client", FakeTavily())

    result = await execute_web_search("test query")

    assert result["status"] == "empty"
    assert result["reason"] == "no_results"


@pytest.mark.asyncio
async def test_tool_executor_rolls_back_once_and_reports_a_failure():
    db = FailingDB()
    events: list[dict] = []
    runtime = FakeRuntime(
        AgentContext(db_session=db, user_id=uuid.uuid4()),
        events,
    )

    async def failing_tool(**kwargs):
        raise SQLAlchemyError("database unavailable")

    with patch("agent._loop.TOOLS_MAP", {"hybrid_search": failing_tool}):
        result = await tool_executor(
            _tool_state("hybrid_search", {"query": "test"}),
            runtime,
        )

    assert db.rollbacks == 1
    envelope = json.loads(result["messages"][0].content)
    assert envelope["status"] == "error"
    assert envelope["tool"] == "hybrid_search"

    assert events[0]["type"] == "tool_start"
    assert events[0]["call_id"] == "call-1"
    assert events[-1]["type"] == "tool_end"
    assert events[-1]["status"] == "error"


@pytest.mark.asyncio
async def test_tool_executor_ends_the_read_transaction_before_returning():
    """The SSE stream must not pin a connection while the model thinks."""
    db = FailingDB()
    runtime = FakeRuntime(AgentContext(db_session=db, user_id=uuid.uuid4()), [])

    async def search_tool(**kwargs):
        return ok("hybrid_search", summary="done", data=[])

    with patch("agent._loop.TOOLS_MAP", {"hybrid_search": search_tool}):
        await tool_executor(_tool_state("hybrid_search", {"query": "test"}), runtime)

    assert db.commits == 1
    assert db.rollbacks == 0


@pytest.mark.asyncio
async def test_tool_executor_ignores_model_supplied_identity_arguments():
    db = FailingDB()
    events: list[dict] = []
    runtime_user = uuid.uuid4()
    runtime = FakeRuntime(AgentContext(db_session=db, user_id=runtime_user), events)
    recorded: dict = {}

    async def recording_tool(query, db_session=None, user_id=None, **kwargs):
        recorded.update(
            {
                "query": query,
                "db_session": db_session,
                "user_id": user_id,
                "kwargs": kwargs,
            }
        )
        return ok("hybrid_search", summary="done", data=[])

    with patch("agent._loop.TOOLS_MAP", {"hybrid_search": recording_tool}):
        await tool_executor(
            _tool_state(
                "hybrid_search",
                {
                    "query": "test",
                    "user_id": "attacker-controlled",
                    "db_session": "attacker-controlled",
                },
            ),
            runtime,
        )

    assert recorded["query"] == "test"
    assert recorded["db_session"] is db
    assert recorded["user_id"] == runtime_user
    assert recorded["kwargs"] == {}


@pytest.mark.asyncio
async def test_tool_executor_emits_internal_document_sources():
    db = FailingDB()
    events: list[dict] = []
    runtime = FakeRuntime(AgentContext(db_session=db, user_id=uuid.uuid4()), events)

    async def search_tool(**kwargs):
        return ok(
            "hybrid_search",
            summary="found",
            data=[
                {
                    "source": "report.pdf",
                    "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "chunk_index": 4,
                    "content": "relevant excerpt",
                    "relevance_score": 0.42,
                }
            ],
        )

    with patch("agent._loop.TOOLS_MAP", {"hybrid_search": search_tool}):
        await tool_executor(_tool_state("hybrid_search", {"query": "test"}), runtime)

    source_events = [event for event in events if event["type"] == "sources"]
    assert len(source_events) == 1
    source = source_events[0]["sources"][0]
    assert source["kind"] == "document"
    assert source["document_id"] == "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    assert source["chunk"] == 4
    assert source["snippet"] == "relevant excerpt"


@pytest.mark.asyncio
async def test_tool_executor_emits_doc_inspector_sources_with_the_requested_document_id():
    db = FailingDB()
    events: list[dict] = []
    runtime = FakeRuntime(AgentContext(db_session=db, user_id=uuid.uuid4()), events)
    document_id = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"

    async def inspect_tool(**kwargs):
        return ok(
            "doc_inspector",
            summary="found",
            data=[
                {
                    "source": "report.pdf",
                    "chunk_index": 4,
                    "content": "surrounding excerpt",
                }
            ],
        )

    with patch("agent._loop.TOOLS_MAP", {"doc_inspector": inspect_tool}):
        await tool_executor(
            _tool_state(
                "doc_inspector",
                {"document_id": document_id, "chunk_index": 4},
            ),
            runtime,
        )

    source_events = [event for event in events if event["type"] == "sources"]
    assert len(source_events) == 1
    source = source_events[0]["sources"][0]
    assert source["kind"] == "document"
    assert source["document_id"] == document_id
    assert source["chunk"] == 4


@pytest.mark.asyncio
async def test_tool_executor_emits_web_sources_and_drops_unsafe_urls():
    db = FailingDB()
    events: list[dict] = []
    runtime = FakeRuntime(AgentContext(db_session=db, user_id=uuid.uuid4()), events)

    async def web_tool(**kwargs):
        return ok(
            "web_search",
            summary="found",
            data=[
                {
                    "title": "Example",
                    "url": "https://example.com/article",
                    "content": "web excerpt",
                },
                {
                    "title": "Unsafe",
                    "url": "javascript:alert(1)",
                    "content": "unsafe",
                },
            ],
        )

    with patch("agent._loop.TOOLS_MAP", {"web_search": web_tool}):
        await tool_executor(_tool_state("web_search", {"query": "test"}), runtime)

    source_events = [event for event in events if event["type"] == "sources"]
    assert len(source_events) == 1
    sources = source_events[0]["sources"]
    assert len(sources) == 1
    assert sources[0]["kind"] == "web"
    assert sources[0]["url"] == "https://example.com/article"
    assert sources[0]["title"] == "Example"
