"""Structured, self-describing results returned by agent tools.

Tool output is internal data for the model, not user-facing prose. Wrapping it
in a small envelope gives the model an unambiguous status to interpret and lets
the application distinguish a genuine empty result from a failure without
parsing provider-specific payloads.

The envelope is deliberately JSON-serializable and stable:

    {"status": "ok", "tool": "metadata_filter", "summary": "...", "data": [...]}
    {"status": "empty", "tool": "hybrid_search", "reason": "no_matches", "message": "..."}
    {"status": "error", "tool": "doc_inspector", "message": "..."}

`status` is the only field callers must branch on. `reason` is a stable
machine-readable code for empty results; `message` is a safe sentence the model
may paraphrase but must not quote as a tool result.
"""

from __future__ import annotations

from typing import Any, Literal

ToolStatus = Literal["ok", "empty", "error"]

# Empty-result reasons used by the tools. Keeping these stable makes the
# distinction between "the account has no documents" and "the filters matched
# nothing" testable and lets the model answer accurately.
NO_DOCUMENTS = "no_documents"
NO_MATCHES = "no_matches"
NOT_FOUND = "not_found"
NO_RESULTS = "no_results"
UNAVAILABLE = "unavailable"


def ok(tool: str, *, summary: str, data: Any = None, **extra: Any) -> dict:
    """A successful result carrying structured data."""
    envelope: dict[str, Any] = {
        "status": "ok",
        "tool": tool,
        "summary": summary,
        "data": data,
    }
    envelope.update(extra)
    return envelope


def empty(tool: str, *, reason: str, message: str, **extra: Any) -> dict:
    """A legitimate empty result. This is not an error."""
    envelope: dict[str, Any] = {
        "status": "empty",
        "tool": tool,
        "reason": reason,
        "message": message,
    }
    envelope.update(extra)
    return envelope


def error(tool: str, *, message: str, **extra: Any) -> dict:
    """A failed tool call. The message must already be client-safe."""
    envelope: dict[str, Any] = {
        "status": "error",
        "tool": tool,
        "message": message,
    }
    envelope.update(extra)
    return envelope


def is_envelope(value: object) -> bool:
    """True when `value` already uses the structured tool-result shape."""
    return (
        isinstance(value, dict)
        and value.get("status") in {"ok", "empty", "error"}
        and isinstance(value.get("tool"), str)
    )
