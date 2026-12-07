"""Tests for the application-level raw-tool-output guard."""

from __future__ import annotations

from agent.output_guard import (
    ToolOutputStreamFilter,
    looks_like_tool_payload,
    sanitize_tool_output,
)


def test_leading_raw_note_payload_is_replaced():
    raw = '[{"note": "No documents matched the given filters."}]'

    assert looks_like_tool_payload([{"note": "No documents matched the given filters."}])
    assert sanitize_tool_output(raw) == "No documents matched those filters."


def test_leading_raw_metadata_payload_is_replaced_with_a_document_list():
    raw = (
        '[{"document_id": "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa", '
        '"filename": "report.pdf", "file_type": "pdf", "status": "COMPLETED", '
        '"chunk_count": 12}]'
    )

    cleaned = sanitize_tool_output(raw)

    assert "report.pdf" in cleaned
    assert "PDF" in cleaned
    assert "Completed" in cleaned
    assert "12 chunks" in cleaned
    assert "document_id" not in cleaned


def test_structured_envelope_is_replaced():
    raw = (
        '{"status": "empty", "tool": "metadata_filter", '
        '"reason": "no_documents", "message": "The user has not uploaded any documents yet."}'
    )

    assert sanitize_tool_output(raw) == "You haven't uploaded any documents yet."


def test_error_envelope_is_not_presented_as_an_empty_result():
    raw = '{"status": "error", "tool": "hybrid_search", "message": "failed"}'

    cleaned = sanitize_tool_output(raw)

    assert "failed" not in cleaned.lower()
    assert "couldn't complete" in cleaned.lower()


def test_normal_prose_passes_through_unchanged():
    text = "The report says revenue grew by 12% in 2025."

    assert sanitize_tool_output(text) == text


def test_unrelated_json_passes_through_unchanged():
    text = '{"answer": 42, "unit": "widgets"}'

    assert sanitize_tool_output(text) == text


def test_fenced_json_code_block_passes_through_unchanged():
    text = '```json\n{"answer": 42}\n```'

    assert sanitize_tool_output(text) == text


def test_fenced_tool_payload_is_replaced():
    text = '```json\n[{"note": "No documents matched the given filters."}]\n```'

    assert sanitize_tool_output(text) == "No documents matched those filters."


def test_stream_filter_releases_normal_prose_immediately():
    stream = ToolOutputStreamFilter()

    assert stream.feed("Hello") == "Hello"
    assert stream.feed(" world") == " world"
    assert stream.flush() == ""


def test_stream_filter_holds_and_replaces_a_leading_payload():
    stream = ToolOutputStreamFilter()

    assert stream.feed('[{"note": "No documents matched') == ""
    assert stream.feed(' the given filters."}]') == "No documents matched those filters."
    assert stream.flush() == ""


def test_stream_filter_holds_and_replaces_a_fenced_tool_payload():
    stream = ToolOutputStreamFilter()

    assert stream.feed("```json\n[{\"note\": \"No documents") == ""
    assert stream.feed(' matched the given filters."}]\n```') == (
        "No documents matched those filters."
    )
    assert stream.flush() == ""


def test_stream_filter_releases_a_normal_fenced_code_block():
    stream = ToolOutputStreamFilter()

    assert stream.feed("```json\n") == ""
    assert stream.feed('{"answer": 42}\n```') == '```json\n{"answer": 42}\n```'
    assert stream.flush() == ""


def test_stream_filter_releases_a_non_tool_json_value():
    stream = ToolOutputStreamFilter()

    assert stream.feed('{"answer": ') == ""
    assert stream.feed("42}") == '{"answer": 42}'
    assert stream.flush() == ""


def test_stream_filter_releases_a_payload_after_the_size_cap():
    stream = ToolOutputStreamFilter(max_buffer=30)

    assert stream.feed('{"unterminated": "') == ""
    assert stream.feed("a" * 20) == '{"unterminated": "' + "a" * 20
    assert stream.flush() == ""
