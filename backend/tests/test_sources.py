"""Tests for citation extraction, merging and checkpoint recovery."""

from __future__ import annotations

import json

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from api.v1.utils.for_chat_api import _checkpoint_sources_for_turn
from tools.sources import build_sources, merge_sources, source_key, valid_http_url


def _envelope(tool: str, data: list) -> str:
    return json.dumps({"status": "ok", "tool": tool, "summary": "found", "data": data})


def test_valid_http_url_accepts_only_http_and_https():
    assert valid_http_url("https://example.com/page") == "https://example.com/page"
    assert valid_http_url("http://example.com") == "http://example.com"
    assert valid_http_url("javascript:alert(1)") is None
    assert valid_http_url("file:///etc/passwd") is None
    assert valid_http_url("https://user:pass@example.com") is None
    assert valid_http_url("not a url") is None


def test_build_sources_for_internal_and_web_results():
    internal = build_sources(
        "hybrid_search",
        {
            "status": "ok",
            "tool": "hybrid_search",
            "data": [
                {
                    "source": "report.pdf",
                    "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                    "chunk_index": 3,
                    "content": "excerpt",
                    "relevance_score": 0.5,
                }
            ],
        },
    )
    assert internal[0]["kind"] == "document"
    assert internal[0]["document_id"] == "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    assert internal[0]["chunk"] == 3

    web = build_sources(
        "web_search",
        {
            "status": "ok",
            "tool": "web_search",
            "data": [
                {"title": "Example", "url": "https://example.com", "content": "text"},
                {"title": "Unsafe", "url": "javascript:alert(1)", "content": "text"},
            ],
        },
    )
    assert len(web) == 1
    assert web[0]["kind"] == "web"
    assert web[0]["url"] == "https://example.com"


def test_merge_sources_preserves_order_and_deduplicates():
    document = {
        "kind": "document",
        "label": "report.pdf",
        "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        "chunk": 1,
    }
    web = {
        "kind": "web",
        "label": "Example",
        "url": "https://example.com",
    }

    merged = merge_sources([], [document, web, document, web])

    assert merged == [document, web]
    assert source_key(document) == ("document", document["document_id"], 1)
    assert source_key(web) == ("web", "https://example.com")


def test_checkpoint_sources_recovers_tool_results_for_one_turn():
    messages = [
        HumanMessage(content="question", id="turn-1"),
        AIMessage(
            content="",
            tool_calls=[{"name": "hybrid_search", "args": {"query": "x"}, "id": "call-1"}],
        ),
        ToolMessage(
            content=_envelope(
                "hybrid_search",
                [
                    {
                        "source": "report.pdf",
                        "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                        "chunk_index": 2,
                        "content": "excerpt",
                    }
                ],
            ),
            tool_call_id="call-1",
            name="hybrid_search",
        ),
        ToolMessage(
            content=_envelope(
                "web_search",
                [{"title": "Example", "url": "https://example.com", "content": "web"}],
            ),
            tool_call_id="call-2",
            name="web_search",
        ),
        AIMessage(content="final answer"),
        HumanMessage(content="next question", id="turn-2"),
        ToolMessage(
            content=_envelope(
                "web_search",
                [{"title": "Other", "url": "https://other.example", "content": "other"}],
            ),
            tool_call_id="call-3",
            name="web_search",
        ),
    ]

    sources = _checkpoint_sources_for_turn(messages, "turn-1")

    assert [source["kind"] for source in sources] == ["document", "web"]
    assert sources[0]["document_id"] == "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    assert sources[1]["url"] == "https://example.com"


def test_checkpoint_sources_recovers_doc_inspector_results():
    messages = [
        HumanMessage(content="question", id="turn-1"),
        ToolMessage(
            content=_envelope(
                "doc_inspector",
                [
                    {
                        "document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
                        "source": "report.pdf",
                        "chunk_index": 5,
                        "content": "surrounding excerpt",
                    }
                ],
            ),
            tool_call_id="call-1",
            name="doc_inspector",
        ),
    ]

    sources = _checkpoint_sources_for_turn(messages, "turn-1")

    assert len(sources) == 1
    assert sources[0]["kind"] == "document"
    assert sources[0]["document_id"] == "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
    assert sources[0]["chunk"] == 5


def test_checkpoint_sources_ignores_malformed_payloads():
    messages = [
        HumanMessage(content="question", id="turn-1"),
        ToolMessage(content="not json", tool_call_id="call-1", name="hybrid_search"),
        ToolMessage(
            content='{"status": "error", "tool": "hybrid_search", "message": "failed"}',
            tool_call_id="call-2",
            name="hybrid_search",
        ),
    ]

    assert _checkpoint_sources_for_turn(messages, "turn-1") == []
