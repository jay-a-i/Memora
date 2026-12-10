import asyncio
import logging
import random
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import cohere
import httpx

from core import EmbeddingError, settings

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = settings.EMBEDDING_MODEL

# The SDK retries on its own by default (max_retries=2), which would multiply
# the policy below and hide how many calls were actually made. Disable it and
# keep one explicit policy: bounded exponential backoff with jitter.
cohere_client = cohere.AsyncClientV2(
    api_key=settings.COHERE_API_KEY,
    timeout=settings.EMBEDDING_TIMEOUT_SECONDS,
    max_retries=0,
)

_RETRYABLE_STATUSES = frozenset({429, 500, 502, 503, 504})

# A module-level alias so tests can replace the sleep without patching the
# global asyncio module.
_sleep = asyncio.sleep


def _retry_after_seconds(exc: Exception) -> float | None:
    """Read a Retry-After header in either seconds or HTTP-date form."""
    headers = getattr(exc, "headers", None)
    if not headers:
        return None

    raw = next(
        (value for key, value in headers.items() if str(key).lower() == "retry-after"),
        None,
    )
    if raw is None:
        return None

    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        pass

    try:
        when = parsedate_to_datetime(str(raw))
    except (TypeError, ValueError, OverflowError):
        logger.warning("Ignoring an unparseable Retry-After header from the embedding provider")
        return None

    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())


def _is_retryable(exc: Exception) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True

    status = getattr(exc, "status_code", None)
    return status in _RETRYABLE_STATUSES


def _backoff_delay(failed_attempt: int, exc: Exception) -> float:
    """Seconds to wait after ``failed_attempt`` (0-based) failed.

    A provider-supplied Retry-After wins over the computed backoff, but both
    are capped by EMBEDDING_RETRY_MAX_SECONDS so one large value cannot hold
    an ingestion slot for an unbounded time.
    """
    retry_after = _retry_after_seconds(exc)
    if retry_after is not None:
        return min(retry_after, settings.EMBEDDING_RETRY_MAX_SECONDS)

    ceiling = min(
        settings.EMBEDDING_RETRY_MAX_SECONDS,
        settings.EMBEDDING_RETRY_BASE_SECONDS * (2**failed_attempt),
    )
    # Full jitter: separate workers that failed together do not retry together.
    return random.uniform(0, ceiling)


def _validate(
    vectors: list[list[float]] | None,
    expected_width: int,
    *,
    expected_count: int,
) -> None:
    """
    Fails loudly when the provider returns a shape the database cannot store.

    Without this, a mismatch surfaces much later as an opaque pgvector
    "expected 1536 dimensions, not 2048" error during ingestion, or as fewer
    embeddings than chunks.
    """
    if not vectors:
        raise EmbeddingError("Embedding provider returned no vectors.")

    if len(vectors) != expected_count:
        raise EmbeddingError(
            f"Embedding provider returned {len(vectors)} vectors for "
            f"{expected_count} inputs."
        )

    for index, vector in enumerate(vectors):
        width = len(vector) if vector is not None else 0
        if width != expected_width:
            raise EmbeddingError(
                f"Embedding dimension mismatch at vector {index}: "
                f"{EMBEDDING_MODEL} returned {width}-dimension vectors but "
                f"the database column is vector({expected_width}). Set "
                f"EMBEDDING_DIMENSIONS to {width} and update "
                f"document_chunks.embedding, or pick a "
                f"{expected_width}-dimension model."
            )


async def _request(
    texts: list[str],
    *,
    input_type: str,
    description: str,
) -> list[list[float]] | None:
    """One embed call with the configured retry policy, or a typed error."""
    attempts = settings.EMBEDDING_MAX_ATTEMPTS
    last_error: Exception | None = None

    for attempt in range(attempts):
        try:
            response = await cohere_client.embed(
                texts=texts,
                model=EMBEDDING_MODEL,
                input_type=input_type,
                embedding_types=["float"],
                output_dimension=settings.EMBEDDING_DIMENSIONS,
            )
            return getattr(getattr(response, "embeddings", None), "float_", None)
        except Exception as e:  # noqa: BLE001 - classified below
            last_error = e
            if not _is_retryable(e) or attempt == attempts - 1:
                break

            delay = _backoff_delay(attempt, e)
            logger.warning(
                "Embedding request for %s failed (%s, status=%s); retry %s/%s in %.2fs",
                description,
                type(e).__name__,
                getattr(e, "status_code", None),
                attempt + 1,
                attempts - 1,
                delay,
            )
            if delay > 0:
                await _sleep(delay)

    raise EmbeddingError(
        f"Embedding request failed for {description} using "
        f"'{EMBEDDING_MODEL}' after {attempts} attempt(s): {last_error}"
    ) from last_error


async def embed_documents(
    texts: list[str],
    batch_size: int | None = None,
) -> list[list[float]]:
    """
    Asynchronously generates dense vector embeddings for text strings in API batches.

    Args:
        texts (List[str]): List of raw text chunks to embed.
        batch_size (int, optional): Number of texts to send per API request.
            Defaults to EMBEDDING_BATCH_SIZE (capped at 96 for Cohere API limits).

    Returns:
        List[List[float]]: One vector per input text, in input order. Returns an
            empty list if `texts` is empty.

    Raises:
        EmbeddingError: If the request fails after the configured retries, or
            the provider returns the wrong number or width of vectors.
    """
    if not texts:
        return []

    # Cohere API strictly caps texts per batch at 96
    max_cohere_batch = 96
    configured_batch = batch_size or settings.EMBEDDING_BATCH_SIZE
    effective_batch_size = min(configured_batch, max_cohere_batch)

    total_chunks = len(texts)
    batches = (total_chunks + effective_batch_size - 1) // effective_batch_size

    all_embeddings: list[list[float]] = []
    for i in range(0, total_chunks, effective_batch_size):
        batch = texts[i : i + effective_batch_size]
        batch_num = (i // effective_batch_size) + 1
        logger.info("Embedding batch %s/%s", batch_num, batches)

        vectors = await _request(
            batch,
            input_type="search_document",
            description=f"batch {batch_num}/{batches}",
        )
        _validate(
            vectors,
            settings.EMBEDDING_DIMENSIONS,
            expected_count=len(batch),
        )
        all_embeddings.extend(vectors)

    return all_embeddings


async def embed_query(query: str) -> list[float]:
    """
    Asynchronously generates a dense vector embedding for the query text.

    Args:
        query (str): raw text to embed.

    Returns:
        List[float]: A single embedding vector.

    Raises:
        ValueError: If `query` is empty.
        EmbeddingError: If the request fails after the configured retries, or
            the provider does not return exactly one vector of the configured
            width.
    """
    if not query or not query.strip():
        raise ValueError("Cannot embed an empty query.")

    vectors = await _request(
        [query],
        input_type="search_query",
        description="query",
    )
    _validate(vectors, settings.EMBEDDING_DIMENSIONS, expected_count=1)
    return vectors[0]
