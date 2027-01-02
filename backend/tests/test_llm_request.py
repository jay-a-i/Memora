"""The configured chat model must only send parameters the app intends.

Reasoning controls were added once without a documented requirement and were
not supported by every OpenRouter model. This test pins request construction so
they cannot silently return: the configured model is called with the normal
chat-completions payload and no `reasoning`/`reasoning_effort` keys.
"""

from __future__ import annotations

import json

import httpx

import agent._loop as loop
from agent._loop import llm
from core.config import Settings

_SSE_RESPONSE = (
    'data: {"id":"chatcmpl-1","object":"chat.completion.chunk","created":1,'
    '"model":"test/llm","choices":[{"index":0,"delta":{"role":"assistant",'
    '"content":"hi"},"finish_reason":null}]}\n\n'
    'data: {"id":"chatcmpl-1","object":"chat.completion.chunk","created":1,'
    '"model":"test/llm","choices":[{"index":0,"delta":{},'
    '"finish_reason":"stop"}]}\n\n'
    "data: [DONE]\n\n"
)


def _chat_model():
    # ``llm`` is the RunnableBinding returned by ``.bind_tools``. The model
    # that actually builds the HTTP payload is its bound runnable.
    return getattr(llm, "bound", llm)


async def _capture_request_body(monkeypatch, prefs) -> dict:
    """Build the real ChatOpenAI client with a mock transport and send a call."""
    monkeypatch.setattr(loop.settings, "OPENROUTER_PROVIDER_PREFS", prefs)
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=_SSE_RESPONSE.encode(),
        )

    transport = httpx.MockTransport(handler)
    real_chat_openai = loop.ChatOpenAI

    def factory(**kwargs):
        kwargs["http_client"] = sync_client
        kwargs["http_async_client"] = async_client
        return real_chat_openai(**kwargs)

    with httpx.Client(transport=transport) as sync_client:
        async with httpx.AsyncClient(transport=transport) as async_client:
            monkeypatch.setattr(loop, "ChatOpenAI", factory)
            model = loop._build_chat_model()
            await model.ainvoke("hello")

    return captured["body"]


def test_request_payload_has_no_reasoning_controls():
    payload = _chat_model()._get_request_payload("hello")

    assert "reasoning" not in payload
    assert "reasoning_effort" not in payload


def test_request_payload_uses_the_configured_model():
    from core import settings

    payload = _chat_model()._get_request_payload("hello")

    assert payload["model"] == settings.LLM


def test_request_payload_caps_the_output_tokens():
    from core import settings

    payload = _chat_model()._get_request_payload("hello")

    # langchain-openai 1.8.6 exposes ``max_tokens`` and serializes it as the
    # OpenRouter-supported ``max_completion_tokens`` field.
    assert payload["max_completion_tokens"] == settings.MAX_OUTPUT_TOKENS_PER_CALL


def test_default_request_payload_has_no_provider_prefs():
    payload = _chat_model()._get_request_payload("hello")

    assert "provider" not in payload
    assert "extra_body" not in payload


async def test_request_body_includes_provider_prefs_with_numeric_prices(monkeypatch):
    from core import settings

    prefs = Settings(
        _env_file=None,
        MODEL_PRICES={
            "test/llm": {
                "input_per_mtok_usd": "0.15",
                "output_per_mtok_usd": "0.60",
            }
        },
        OPENROUTER_PROVIDER_PREFS=(
            '{"max_price": {"prompt": 0.15, "completion": 0.60}, '
            '"data_collection": "deny", "require_parameters": true, '
            '"allow_fallbacks": true}'
        ),
    ).OPENROUTER_PROVIDER_PREFS

    body = await _capture_request_body(monkeypatch, prefs)

    assert body["provider"] == prefs
    assert isinstance(body["provider"]["max_price"]["prompt"], (int, float))
    assert not isinstance(body["provider"]["max_price"]["prompt"], bool)
    assert isinstance(body["provider"]["max_price"]["completion"], (int, float))
    assert not isinstance(body["provider"]["max_price"]["completion"], bool)
    # Existing request parameters are unchanged.
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
    assert body["max_completion_tokens"] == settings.MAX_OUTPUT_TOKENS_PER_CALL


async def test_request_body_omits_provider_when_prefs_are_empty(monkeypatch):
    body = await _capture_request_body(monkeypatch, {})

    assert "provider" not in body
    assert "extra_body" not in body
    assert body["stream"] is True
    assert body["stream_options"] == {"include_usage": True}
