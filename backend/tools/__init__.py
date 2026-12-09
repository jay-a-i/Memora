from .doc_inspector import DOC_INSPECTOR_SCHEMA, execute_doc_inspector
from .hybrid_search import HYBRID_SEARCH_SCHEMA, execute_hybrid_search
from .metadata_filter import METADATA_FILTER_SCHEMA, execute_metadata_filter
from .output_guard import ToolOutputStreamFilter, looks_like_tool_payload, sanitize_tool_output
from .results import NO_DOCUMENTS, NO_MATCHES, NOT_FOUND, NO_RESULTS, UNAVAILABLE, empty, error, is_envelope, ok
from .sources import build_sources, merge_sources, source_key, valid_http_url
from .web_search import WEB_SEARCH_SCHEMA, execute_web_search

tool_schemas = [
    HYBRID_SEARCH_SCHEMA,
    DOC_INSPECTOR_SCHEMA,
    METADATA_FILTER_SCHEMA,
    WEB_SEARCH_SCHEMA,
]

TOOLS_MAP = {
    "hybrid_search": execute_hybrid_search,
    "doc_inspector": execute_doc_inspector,
    "metadata_filter": execute_metadata_filter,
    "web_search": execute_web_search,
}


_TOOL_LABELS = {
    "hybrid_search": "Searching your documents…",
    "doc_inspector": "Inspecting a document…",
    "web_search": "Searching the web…",
    "metadata_filter": "Checking your documents…",
}

_TOOL_ERROR_MESSAGES = {
    "hybrid_search": "The document search could not be completed.",
    "doc_inspector": "The document could not be inspected.",
    "metadata_filter": "The document list could not be retrieved.",
    "web_search": "The web search could not be completed.",
}

__all__ = [
    "DOC_INSPECTOR_SCHEMA",
    "HYBRID_SEARCH_SCHEMA",
    "NO_DOCUMENTS",
    "NO_MATCHES", 
    "NO_RESULTS", 
    "NOT_FOUND",
    "METADATA_FILTER_SCHEMA",
    "_TOOL_ERROR_MESSAGES",
    "ToolOutputStreamFilter",
    "_TOOL_LABELS",
    "TOOLS_MAP",
    "UNAVAILABLE",
    "WEB_SEARCH_SCHEMA",
    "build_sources",
    "empty",
    "error",
    "execute_doc_inspector",
    "execute_hybrid_search",
    "execute_metadata_filter",
    "execute_web_search",
    "is_envelope",
    "looks_like_tool_payload",
    "merge_sources",
    "ok",
    "sanitize_tool_output",
    "source_key",
    "tool_schemas",
    "valid_http_url",
]
