"""Application-level guard against raw tool payloads in assistant answers.

Prompting alone is not a reliable boundary: a model can still echo a tool
result verbatim. This module recognises the payload shapes the tools produce
and replaces them with a natural-language summary. It is deliberately
conservative -- ordinary prose, fenced code, and unrelated JSON pass through
unchanged -- so it cannot silently rewrite a legitimate answer.
"""

from __future__ import annotations

import json
import re

TOOL_NAMES = {"hybrid_search", "doc_inspector", "metadata_filter", "web_search"}

_EMPTY_MESSAGES = {
    "no_documents": "You haven't uploaded any documents yet.",
    "no_matches": "No documents matched those filters.",
    "not_found": "I couldn't find that document or excerpt.",
    "no_results": "I couldn't find any web results for that search.",
    "unavailable": "That tool is not available right now.",
}

_ERROR_MESSAGE = (
    "I couldn't complete that request because a tool was unavailable. Please try again."
)


def _as_list(value: object) -> list:
    return value if isinstance(value, list) else []


def _format_documents(items: list) -> str:
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue

        filename = item.get("filename") or item.get("label") or item.get("source")
        if not isinstance(filename, str) or not filename.strip():
            continue

        details: list[str] = []
        file_type = item.get("file_type")
        if isinstance(file_type, str) and file_type.strip():
            details.append(file_type.strip().upper())

        status = item.get("status")
        if isinstance(status, str) and status.strip():
            details.append(status.strip().title())

        chunk_count = item.get("chunk_count")
        if isinstance(chunk_count, int) and not isinstance(chunk_count, bool):
            details.append(f"{chunk_count} chunk{'s' if chunk_count != 1 else ''}")

        suffix = f" ({', '.join(details)})" if details else ""
        lines.append(f"- {filename.strip()}{suffix}")

    if not lines:
        return "I found documents in your knowledge base, but could not read their details."

    count = len(lines)
    return f"You have {count} document{'s' if count != 1 else ''}:\n" + "\n".join(lines)


def _format_web(items: list) -> str:
    lines: list[str] = []
    for item in items:
        if not isinstance(item, dict):
            continue

        title = item.get("title") or item.get("label")
        url = item.get("url")
        if isinstance(title, str) and isinstance(url, str):
            lines.append(f"- [{title.strip()}]({url.strip()})")
        elif isinstance(title, str) and title.strip():
            lines.append(f"- {title.strip()}")
        elif isinstance(url, str) and url.strip():
            lines.append(f"- {url.strip()}")

    if not lines:
        return "I found web results, but could not read their details."

    count = len(lines)
    return f"I found {count} web result{'s' if count != 1 else ''}:\n" + "\n".join(lines)


def _format_excerpts(items: list) -> str:
    count = len(items)
    return f"I retrieved {count} excerpt{'s' if count != 1 else ''} from the document."


def _classify_payload(payload: object) -> str | None:
    """Return a payload category, or None when it is not a tool result."""
    if isinstance(payload, dict):
        if payload.get("tool") in TOOL_NAMES and payload.get("status") in {"ok", "empty", "error"}:
            return "envelope"

        if "error" in payload and len(payload) <= 4:
            return "error"
        if "note" in payload and len(payload) <= 4:
            return "note"
        if "warning" in payload and len(payload) <= 4:
            return "warning"

        if isinstance(payload.get("results"), list):
            return "web"
        if isinstance(payload.get("documents"), list):
            return "documents"
        if isinstance(payload.get("chunks"), list):
            return "excerpts"

        if "document_id" in payload and ("filename" in payload or "source" in payload):
            return "documents"
        if "url" in payload and ("title" in payload or "content" in payload):
            return "web"
        if "chunk_index" in payload and "content" in payload:
            return "excerpts"

        return None

    if isinstance(payload, list) and payload:
        if not all(isinstance(item, dict) for item in payload):
            return None

        keys: set[str] = set()
        for item in payload:
            keys.update(item.keys())

        if "document_id" in keys and ("filename" in keys or "source" in keys):
            return "documents"
        if "url" in keys and ("title" in keys or "content" in keys):
            return "web"
        if "chunk_index" in keys and "content" in keys:
            return "excerpts"
        if "note" in keys or "error" in keys or "warning" in keys:
            return "note"

    return None


def looks_like_tool_payload(payload: object) -> bool:
    return _classify_payload(payload) is not None


def _fallback_for_envelope(payload: dict) -> str:
    status = payload.get("status")
    tool = payload.get("tool")

    if status == "error":
        return _ERROR_MESSAGE

    if status == "empty":
        reason = payload.get("reason")
        return _EMPTY_MESSAGES.get(reason, "The tool returned no results.")

    data = payload.get("data")

    if tool == "metadata_filter":
        return _format_documents(_as_list(data))

    if tool == "hybrid_search":
        items = _as_list(data)
        return f"I found {len(items)} relevant excerpt{'s' if len(items) != 1 else ''} in your documents."

    if tool == "doc_inspector":
        return _format_excerpts(_as_list(data))

    if tool == "web_search":
        return _format_web(_as_list(data))

    return "The tool returned structured data that could not be shown directly."


def fallback_for_payload(payload: object) -> str:
    """Build a natural-language replacement for a recognised tool payload."""
    category = _classify_payload(payload)

    if category == "envelope" and isinstance(payload, dict):
        return _fallback_for_envelope(payload)

    if category == "documents":
        items = payload if isinstance(payload, list) else [payload]
        return _format_documents(items)

    if category == "web":
        items = payload if isinstance(payload, list) else [payload]
        return _format_web(items)

    if category == "excerpts":
        items = payload if isinstance(payload, list) else [payload]
        return _format_excerpts(items)

    if category == "error":
        return _ERROR_MESSAGE

    if category == "warning":
        return "I couldn't find that information."

    if category == "note":
        if isinstance(payload, list):
            note = " ".join(
                str(item.get("note", "")) for item in payload if isinstance(item, dict)
            ).lower()
        elif isinstance(payload, dict):
            note = str(payload.get("note", "")).lower()
        else:
            note = ""

        if "no documents matched" in note or "no documents" in note:
            return _EMPTY_MESSAGES["no_matches"]
        if "knowledge base" in note:
            return "I couldn't find relevant information in your knowledge base."
        return "No results were found."

    return "The tool returned structured data that could not be shown directly."


def _json_value_end(text: str) -> int | None:
    """Return the index just past a complete JSON object/array at position 0."""
    if not text or text[0] not in "[{":
        return None

    depth = 0
    in_string = False
    escaped = False

    for index, char in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue

        if char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
        elif char in "]}":
            depth -= 1
            if depth == 0:
                return index + 1

    return None


def _parse_json(text: str) -> object | None:
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def sanitize_tool_output(text: str) -> str:
    """Replace a raw tool payload in a completed answer with natural language."""
    if not text:
        return text

    stripped = text.strip()
    if not stripped:
        return text

    # The whole answer is a payload.
    payload = _parse_json(stripped)
    if payload is not None and looks_like_tool_payload(payload):
        return fallback_for_payload(payload)

    # A payload at the very start, optionally followed by prose.
    if stripped[0] in "[{":
        end = _json_value_end(stripped)
        if end is not None:
            payload = _parse_json(stripped[:end])
            if payload is not None and looks_like_tool_payload(payload):
                remainder = stripped[end:].lstrip()
                fallback = fallback_for_payload(payload)
                return f"{fallback}\n\n{remainder}" if remainder else fallback

    # A fenced JSON block that is actually a tool payload.
    fenced = re.compile(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", re.DOTALL | re.IGNORECASE)

    def replace_fence(match: re.Match[str]) -> str:
        payload = _parse_json(match.group(1))
        if payload is not None and looks_like_tool_payload(payload):
            return fallback_for_payload(payload)
        return match.group(0)

    return fenced.sub(replace_fence, text)


class ToolOutputStreamFilter:
    """Streaming filter that holds back a leading JSON tool payload.

    Normal prose is released immediately. A response that begins with ``{`` or
    ``[`` is buffered only until the JSON value is complete (or a size cap is
    reached), so a raw tool result never reaches the client while a legitimate
    JSON answer still does.
    """

    def __init__(self, max_buffer: int = 8192) -> None:
        self._buffer = ""
        self._passthrough = False
        self._max_buffer = max_buffer

    def reset(self) -> None:
        self._buffer = ""
        self._passthrough = False

    def feed(self, text: str) -> str:
        if not text:
            return ""

        if self._passthrough:
            return text

        self._buffer += text
        stripped = self._buffer.lstrip()

        if not stripped:
            return ""

        if stripped[0] == "`":
            # Hold a possible fenced block just long enough to tell whether it
            # is a code fence. A fenced tool payload must not reach the client
            # either, while ordinary fenced code passes through unchanged.
            if len(stripped) < 3:
                if len(self._buffer) > self._max_buffer:
                    self._passthrough = True
                    output = self._buffer
                    self._buffer = ""
                    return output
                return ""

            if not stripped.startswith("```"):
                self._passthrough = True
                output = self._buffer
                self._buffer = ""
                return output

            closing = stripped.find("\n```", 3)
            if closing == -1:
                if len(self._buffer) > self._max_buffer:
                    self._passthrough = True
                    output = self._buffer
                    self._buffer = ""
                    return output
                return ""

            end = closing + 4
            newline = stripped.find("\n", end)
            if newline != -1:
                end = newline + 1

            block = stripped[:end]
            remainder = stripped[end:]
            self._passthrough = True
            self._buffer = ""
            return sanitize_tool_output(block) + remainder

        if stripped[0] not in "[{":
            self._passthrough = True
            output = self._buffer
            self._buffer = ""
            return output

        end = _json_value_end(stripped)
        if end is None:
            if len(self._buffer) > self._max_buffer:
                self._passthrough = True
                output = self._buffer
                self._buffer = ""
                return output
            return ""

        payload = _parse_json(stripped[:end])
        if payload is not None and looks_like_tool_payload(payload):
            remainder = stripped[end:]
            self._passthrough = True
            self._buffer = ""
            return fallback_for_payload(payload) + remainder

        self._passthrough = True
        output = self._buffer
        self._buffer = ""
        return output

    def flush(self) -> str:
        if not self._buffer:
            return ""

        output = sanitize_tool_output(self._buffer)
        self._buffer = ""
        self._passthrough = True
        return output
