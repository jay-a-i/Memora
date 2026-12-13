"""The configured chat model must only send parameters the app intends.

Reasoning controls were added once without a documented requirement and were
not supported by every OpenRouter model. This test pins request construction so
they cannot silently return: the configured model is called with the normal
chat-completions payload and no `reasoning`/`reasoning_effort` keys.
"""

from __future__ import annotations

from agent._loop import llm


def _chat_model():
    # ``llm`` is the RunnableBinding returned by ``.bind_tools``. The model
    # that actually builds the HTTP payload is its bound runnable.
    return getattr(llm, "bound", llm)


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
