import asyncio
import hashlib
import logging
import re

from tavily import TavilyClient

from core import settings

from .results import NO_RESULTS, empty, error, ok
from .sources import valid_http_url

logger = logging.getLogger(__name__)

WEB_SEARCH_SCHEMA = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "A tool that searches the live internet for up-to-date information, real-time news, current facts, "
            "and specific web references. Use this tool whenever the user asks a question about recent events, "
            "temporal data, or information outside of your static training cutoff knowledge limit. Always query "
            "using concise keywords rather than conversational sentences."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The specific keyword-based search query.",
                }
            },
            "required": ["query"],
        },
    },
}

tavily_client = TavilyClient(api_key=settings.TAVILY_API_KEY) if settings.TAVILY_API_KEY else None

MAX_RESULTS = 5
MAX_CONTENT_CHARS = 1500  # Raw page text is truncated to bound context growth.

# A document can try to make the model copy private content into a search
# query, which would send it to Tavily. These shapes are not useful keywords.
_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_LONG_DIGITS_RE = re.compile(r"\d{6,}")
# A hash-like hex run that contains at least one digit, so ordinary long words
# made only of a-f characters are not rejected.
_LONG_HEX_RE = re.compile(r"\b(?=[0-9a-fA-F]*\d)[0-9a-fA-F]{24,}\b")

_IDENTIFIER_MESSAGE = (
    "The search query looks like it contains a private identifier or token. "
    "Rephrase it as keywords without IDs, hashes, codes or personal data."
)


def _query_hash(query: str) -> str:
    """Pseudonym for logs; a rejected query may itself contain private data."""
    return hashlib.sha256(query.encode("utf-8")).hexdigest()[:12]


def _reject_query(query: str, reason: str, message: str) -> dict:
    logger.warning("Rejected web_search query %s (%s)", _query_hash(query), reason)
    return error("web_search", message=message)


def _query_rejection(query: str) -> dict | None:
    """Returns an error envelope for a query that must not leave the server."""
    if len(query) > settings.WEB_SEARCH_MAX_QUERY_CHARS:
        return _reject_query(
            query,
            "too_long",
            "The search query is too long. Keep it under "
            f"{settings.WEB_SEARCH_MAX_QUERY_CHARS} characters.",
        )

    if _UUID_RE.search(query) or _LONG_DIGITS_RE.search(query) or _LONG_HEX_RE.search(query):
        return _reject_query(query, "identifier_like", _IDENTIFIER_MESSAGE)

    return None


async def execute_web_search(query: str, **kwargs) -> dict:
    """
    Executes a web search asynchronously using Tavily.
    Accepts **kwargs to safely ingest unneeded parameters like db_session.
    """
    if not isinstance(query, str) or not query.strip():
        return error("web_search", message="The search query was empty.")

    query = query.strip()
    rejection = _query_rejection(query)
    if rejection is not None:
        return rejection

    if not tavily_client:
        return error(
            "web_search",
            message=(
                "Web search is not configured on this server. "
                "Answer from the knowledge base instead."
            ),
        )

    try:
        response = await asyncio.to_thread(
            tavily_client.search,
            query=query,
            search_depth="basic",
            max_results=MAX_RESULTS,
        )
    except Exception as e:
        # This is an external-provider failure, not a database transaction.
        # Return a safe error envelope so the model can explain the limitation
        # without exposing provider internals.
        logger.exception("Web search failed")
        return error(
            "web_search",
            message="The web search could not be completed. Please try again.",
        )

    results = []
    for item in response.get("results", []):
        if not isinstance(item, dict):
            continue

        url = valid_http_url(item.get("url"))
        if url is None:
            # Never cite a non-HTTP(S) or malformed URL.
            continue

        title = item.get("title")
        raw_content = item.get("content")
        content = raw_content[:MAX_CONTENT_CHARS] if isinstance(raw_content, str) else ""
        results.append(
            {
                "title": title.strip() if isinstance(title, str) and title.strip() else url,
                "url": url,
                "content": content,
            }
        )

    if not results:
        return empty(
            "web_search",
            reason=NO_RESULTS,
            message="No usable web results were found for this query.",
            query=query,
        )

    return ok(
        "web_search",
        summary=f"Found {len(results)} web result(s).",
        data=results,
        query=query,
    )
