"""Build user-facing source citations from structured tool results.

Only values that actually came back from a tool are used. Internal sources are
identified by document id plus chunk index; external sources are identified by
their real URL. Nothing is invented when a field is missing.
"""

from __future__ import annotations

from urllib.parse import urlparse
from uuid import UUID

from .results import is_envelope

MAX_SNIPPET_CHARS = 300


def valid_http_url(value: object) -> str | None:
    """Return a normalized absolute HTTP(S) URL, or None when it is unsafe."""
    if not isinstance(value, str):
        return None

    candidate = value.strip()
    if not candidate:
        return None

    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None

    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None

    # Reject credentials embedded in the URL; they are never needed for a
    # citation and would leak into the rendered link.
    if parsed.username or parsed.password:
        return None

    return candidate


def _as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _as_float(value: object) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _document_sources(rows: object, default_document_id: object = None) -> list[dict]:
    if not isinstance(rows, list):
        return []

    sources: list[dict] = []
    seen: set[tuple] = set()

    for row in rows:
        if not isinstance(row, dict):
            continue

        document_id = row.get("document_id") or default_document_id
        if not isinstance(document_id, str):
            continue
        try:
            UUID(document_id)
        except (ValueError, TypeError):
            continue

        label = row.get("source") or row.get("filename")
        if not isinstance(label, str) or not label.strip():
            continue

        chunk = _as_int(row.get("chunk_index"))
        key = (document_id, chunk)
        if key in seen:
            continue
        seen.add(key)

        content = row.get("content")
        snippet = str(content)[:MAX_SNIPPET_CHARS] if content is not None else None

        sources.append(
            {
                "kind": "document",
                "label": label.strip(),
                "filename": label.strip(),
                "document_id": document_id,
                "chunk": chunk,
                "score": _as_float(row.get("relevance_score")),
                "snippet": snippet,
            }
        )

    return sources


def _web_sources(rows: object) -> list[dict]:
    if not isinstance(rows, list):
        return []

    sources: list[dict] = []
    seen: set[str] = set()

    for row in rows:
        if not isinstance(row, dict):
            continue

        url = valid_http_url(row.get("url"))
        if url is None or url in seen:
            continue
        seen.add(url)

        title = row.get("title")
        label = title.strip() if isinstance(title, str) and title.strip() else url

        content = row.get("content")
        snippet = str(content)[:MAX_SNIPPET_CHARS] if content is not None else None

        sources.append(
            {
                "kind": "web",
                "label": label,
                "title": label,
                "url": url,
                "snippet": snippet,
            }
        )

    return sources


def build_sources(
    tool_name: str,
    result: object,
    *,
    document_id: object = None,
) -> list[dict]:
    """Extract citations from one tool result, preserving result order.

    ``document_id`` supplies the identity for doc_inspector results, whose
    rows carry a filename and chunk index but not the document UUID.
    """
    if not is_envelope(result) or result.get("status") != "ok":
        return []

    data = result.get("data")

    if tool_name == "hybrid_search":
        return _document_sources(data)

    if tool_name == "doc_inspector":
        return _document_sources(data, default_document_id=document_id)

    if tool_name == "web_search":
        return _web_sources(data)

    return []


def source_key(source: dict) -> tuple:
    """Stable identity for a citation, used to deduplicate repeated events."""
    if source.get("kind") == "web" or source.get("url"):
        return ("web", source.get("url"))
    return (
        "document",
        source.get("document_id") or source.get("label"),
        source.get("chunk"),
    )


def merge_sources(collected: list[dict], incoming: object) -> list[dict]:
    """Append new citations, preserving first-seen order and dropping repeats."""
    if not isinstance(incoming, list):
        return collected

    seen = {source_key(source) for source in collected}

    for source in incoming:
        if not isinstance(source, dict):
            continue
        key = source_key(source)
        if key in seen:
            continue
        seen.add(key)
        collected.append(source)

    return collected
