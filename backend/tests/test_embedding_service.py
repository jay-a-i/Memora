"""Embedding provider policy: timeout, retries and response validation."""

from __future__ import annotations

from types import SimpleNamespace

import cohere
import httpx
import pytest

from core import EmbeddingError, settings
from services import embedding


class StubClient:
    """Returns queued responses or raises queued exceptions, in order."""

    def __init__(self, *results) -> None:
        self.results = list(results)
        self.calls: list[dict] = []

    async def embed(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result


def _response(vectors: list[list[float]]):
    return SimpleNamespace(embeddings=SimpleNamespace(float_=vectors))


@pytest.fixture(autouse=True)
def sleeps(monkeypatch):
    delays: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        delays.append(seconds)

    monkeypatch.setattr(embedding, "_sleep", fake_sleep)
    return delays


@pytest.fixture
def use_client(monkeypatch):
    def install(*results) -> StubClient:
        stub = StubClient(*results)
        monkeypatch.setattr(embedding, "cohere_client", stub)
        return stub

    return install


def test_client_has_an_explicit_timeout_and_sdk_retries_disabled():
    wrapper = embedding.cohere_client._client_wrapper

    assert wrapper.get_timeout() == settings.EMBEDDING_TIMEOUT_SECONDS
    assert wrapper.get_max_retries() == 0


async def test_429_is_retried_then_succeeds(use_client, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    stub = use_client(
        cohere.errors.TooManyRequestsError(body={}, headers={"Retry-After": "2"}),
        _response([[0.1, 0.2]]),
    )

    vectors = await embedding.embed_documents(["hello"])

    assert vectors == [[0.1, 0.2]]
    assert len(stub.calls) == 2
    assert sleeps == [2.0]


async def test_retry_after_is_capped_by_the_maximum_delay(use_client, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    monkeypatch.setattr(settings, "EMBEDDING_RETRY_MAX_SECONDS", 3.0)
    use_client(
        cohere.errors.TooManyRequestsError(body={}, headers={"Retry-After": "600"}),
        _response([[0.1, 0.2]]),
    )

    await embedding.embed_documents(["hello"])

    assert sleeps == [3.0]


async def test_exponential_backoff_without_retry_after_uses_jitter(use_client, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    monkeypatch.setattr(settings, "EMBEDDING_RETRY_BASE_SECONDS", 2.0)
    monkeypatch.setattr(settings, "EMBEDDING_RETRY_MAX_SECONDS", 10.0)
    use_client(
        cohere.errors.InternalServerError(body={}),
        cohere.errors.ServiceUnavailableError(body={}),
        _response([[0.1, 0.2]]),
    )

    await embedding.embed_documents(["hello"])

    assert len(sleeps) == 2
    assert 0 <= sleeps[0] <= 2.0
    assert 0 <= sleeps[1] <= 4.0


async def test_repeated_failure_raises_after_the_configured_attempts(use_client, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    monkeypatch.setattr(settings, "EMBEDDING_MAX_ATTEMPTS", 3)
    error = cohere.errors.TooManyRequestsError(body={})
    stub = use_client(error, error, error)

    with pytest.raises(EmbeddingError) as raised:
        await embedding.embed_documents(["hello"])

    assert len(stub.calls) == 3
    assert len(sleeps) == 2
    assert "after 3 attempt(s)" in str(raised.value)
    assert raised.value.__cause__ is error


async def test_non_retryable_client_error_is_raised_immediately(use_client, sleeps, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    stub = use_client(cohere.errors.BadRequestError(body={}))

    with pytest.raises(EmbeddingError):
        await embedding.embed_documents(["hello"])

    assert len(stub.calls) == 1
    assert sleeps == []


async def test_connection_errors_are_retried(use_client, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    stub = use_client(httpx.ConnectError("refused"), _response([[0.1, 0.2]]))

    vectors = await embedding.embed_documents(["hello"])

    assert vectors == [[0.1, 0.2]]
    assert len(stub.calls) == 2


async def test_wrong_vector_count_is_rejected(use_client, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    stub = use_client(_response([[0.1, 0.2]]))

    with pytest.raises(EmbeddingError) as raised:
        await embedding.embed_documents(["one", "two"])

    assert "1 vectors for 2 inputs" in str(raised.value)
    assert len(stub.calls) == 1


async def test_wrong_width_is_rejected_for_documents(use_client, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 3)
    use_client(_response([[0.1, 0.2]]))

    with pytest.raises(EmbeddingError) as raised:
        await embedding.embed_documents(["hello"])

    message = str(raised.value)
    assert "2-dimension" in message
    assert "vector(3)" in message


async def test_embed_query_requires_exactly_one_vector(use_client, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    use_client(_response([]))

    with pytest.raises(EmbeddingError) as empty:
        await embedding.embed_query("hello")

    assert "no vectors" in str(empty.value)

    use_client(_response([[0.1, 0.2], [0.3, 0.4]]))

    with pytest.raises(EmbeddingError) as extra:
        await embedding.embed_query("hello")

    assert "2 vectors for 1 inputs" in str(extra.value)


async def test_embed_query_wrong_width_is_rejected(use_client, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 3)
    use_client(_response([[0.1, 0.2]]))

    with pytest.raises(EmbeddingError) as raised:
        await embedding.embed_query("hello")

    assert "2-dimension" in str(raised.value)


async def test_embed_query_success_uses_search_query_input_type(use_client, monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_DIMENSIONS", 2)
    stub = use_client(_response([[0.1, 0.2]]))

    vector = await embedding.embed_query("hello")

    assert vector == [0.1, 0.2]
    assert stub.calls[0]["input_type"] == "search_query"
    assert stub.calls[0]["texts"] == ["hello"]


async def test_blank_query_is_rejected_without_a_provider_call(use_client):
    stub = use_client()

    with pytest.raises(ValueError):
        await embedding.embed_query("   ")

    assert stub.calls == []


async def test_empty_documents_input_returns_empty_without_a_provider_call(use_client):
    stub = use_client()

    assert await embedding.embed_documents([]) == []
    assert stub.calls == []
