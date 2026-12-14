"""Metering inside the agent nodes: usage capture, estimates and the cap."""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage

import agent._loop as loop
from agent.state import AgentContext
from core import settings
from services.metering import UsageMeter
from services.pricing import llm_cost_units


class FakeRuntime:
    def __init__(self, context: AgentContext) -> None:
        self.context = context
        self.events: list[dict] = []
        self.stream_writer = self.events.append


class StubModel:
    def __init__(self, response: AIMessage) -> None:
        self.response = response
        self.calls = 0

    async def ainvoke(self, _messages, **_kwargs):
        self.calls += 1
        return self.response


class FailingModel:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error or RuntimeError("provider failed")
        self.calls = 0

    async def ainvoke(self, _messages, **_kwargs):
        self.calls += 1
        raise self.error


class FailingAfterTextModel:
    """A provider that streams some text and then drops the request."""

    def __init__(self, meter: UsageMeter, text: str = "x" * 400) -> None:
        self.meter = meter
        self.text = text
        self.calls = 0

    async def ainvoke(self, _messages, **_kwargs):
        self.calls += 1
        self.meter.add_streamed_text(self.text)
        raise RuntimeError("provider failed mid-stream")


def _state(text: str = "hello") -> dict:
    return {"messages": [HumanMessage(content=text)]}


async def test_llm_node_records_provider_usage(monkeypatch):
    response = AIMessage(
        content="Hi there.",
        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    )
    stub = StubModel(response)
    monkeypatch.setattr(loop, "llm", stub)
    meter = UsageMeter()

    result = await loop.llm_node(
        _state(), FakeRuntime(AgentContext(meter=meter))
    )

    assert result["messages"] == [response]
    usage = meter.llm_calls[0]
    assert (usage.input_tokens, usage.output_tokens, usage.estimated) == (10, 5, False)
    # (10 * $1 + 5 * $2) / 1M * 1M units/USD = 20 units.
    assert usage.units == 20


async def test_llm_node_does_not_bill_a_call_that_raised(monkeypatch):
    failing = FailingModel()
    monkeypatch.setattr(loop, "llm", failing)
    meter = UsageMeter()

    with pytest.raises(RuntimeError, match="provider failed"):
        await loop.llm_node(_state(), FakeRuntime(AgentContext(meter=meter)))

    assert failing.calls == 1
    assert meter.llm_calls == []
    assert meter.total_units == 0
    assert meter.active is False


async def test_a_provider_failure_after_text_bills_the_estimate(monkeypatch):
    meter = UsageMeter()
    failing = FailingAfterTextModel(meter)
    monkeypatch.setattr(loop, "llm", failing)

    with pytest.raises(RuntimeError, match="provider failed mid-stream"):
        await loop.llm_node(_state(), FakeRuntime(AgentContext(meter=meter)))

    assert failing.calls == 1
    assert len(meter.llm_calls) == 1
    usage = meter.llm_calls[0]
    assert usage.estimated is True
    assert usage.input_tokens == meter.prompt_tokens
    assert usage.input_tokens > 0
    assert usage.output_tokens == 100
    assert usage.units == llm_cost_units(settings.LLM, usage.input_tokens, 100)
    assert meter.active is False
    assert meter.finalize_interrupted(settings.LLM) == 0


async def test_a_later_failure_bills_only_the_completed_call(monkeypatch):
    response = AIMessage(
        content="First answer.",
        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    )
    meter = UsageMeter()
    runtime = FakeRuntime(AgentContext(meter=meter))

    monkeypatch.setattr(loop, "llm", StubModel(response))
    await loop.llm_node(_state(), runtime)

    monkeypatch.setattr(loop, "llm", FailingModel())
    with pytest.raises(RuntimeError, match="provider failed"):
        await loop.llm_node(_state("second"), runtime)

    assert len(meter.llm_calls) == 1
    assert meter.total_units == 20
    assert meter.active is False


async def test_llm_node_estimates_when_usage_is_missing(monkeypatch):
    response = AIMessage(content="x" * 400)
    monkeypatch.setattr(loop, "llm", StubModel(response))
    meter = UsageMeter()

    await loop.llm_node(_state(), FakeRuntime(AgentContext(meter=meter)))

    usage = meter.llm_calls[0]
    assert usage.estimated is True
    assert usage.input_tokens > 0
    assert usage.output_tokens > 0
    assert usage.units >= 1


async def test_a_length_limited_answer_gets_a_notice(monkeypatch):
    response = AIMessage(
        content="A partial answer.",
        response_metadata={"finish_reason": "length"},
        usage_metadata={"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
    )
    monkeypatch.setattr(loop, "llm", StubModel(response))
    runtime = FakeRuntime(AgentContext(meter=UsageMeter()))

    result = await loop.llm_node(_state(), runtime)

    content = result["messages"][0].content
    assert content.startswith("A partial answer.")
    assert loop.LENGTH_LIMIT_NOTICE in content
    assert runtime.events == [
        {"type": "notice", "message": loop.LENGTH_LIMIT_NOTICE}
    ]


async def test_a_normal_finish_gets_no_length_notice(monkeypatch):
    response = AIMessage(
        content="Complete answer.",
        response_metadata={"finish_reason": "stop"},
    )
    monkeypatch.setattr(loop, "llm", StubModel(response))
    runtime = FakeRuntime(AgentContext(meter=UsageMeter()))

    result = await loop.llm_node(_state(), runtime)

    assert result["messages"][0].content == "Complete answer."
    assert runtime.events == []


async def test_langchain_concatenated_length_finish_gets_a_notice(monkeypatch):
    # A real stream concatenates each chunk's finish reason, so the spike saw
    # "stopstop". A length-limited stream can therefore report "lengthlength".
    response = AIMessage(
        content="A partial answer.",
        response_metadata={"finish_reason": "lengthlength"},
    )
    monkeypatch.setattr(loop, "llm", StubModel(response))
    runtime = FakeRuntime(AgentContext(meter=UsageMeter()))

    result = await loop.llm_node(_state(), runtime)

    content = result["messages"][0].content
    assert content.startswith("A partial answer.")
    assert loop.LENGTH_LIMIT_NOTICE in content
    assert runtime.events == [
        {"type": "notice", "message": loop.LENGTH_LIMIT_NOTICE}
    ]


async def test_langchain_concatenated_stop_finish_gets_no_notice(monkeypatch):
    response = AIMessage(
        content="Complete answer.",
        response_metadata={"finish_reason": "stopstop"},
    )
    monkeypatch.setattr(loop, "llm", StubModel(response))
    runtime = FakeRuntime(AgentContext(meter=UsageMeter()))

    result = await loop.llm_node(_state(), runtime)

    assert result["messages"][0].content == "Complete answer."
    assert runtime.events == []


async def test_a_length_limited_tool_call_gets_no_notice(monkeypatch):
    response = AIMessage(
        content="",
        response_metadata={"finish_reason": "length"},
        tool_calls=[{"name": "web_search", "args": {"query": "news"}, "id": "c1"}],
    )
    monkeypatch.setattr(loop, "llm", StubModel(response))
    runtime = FakeRuntime(AgentContext(meter=UsageMeter()))

    result = await loop.llm_node(_state(), runtime)

    assert result["messages"][0].content == ""
    assert runtime.events == []


async def test_llm_node_refuses_to_call_the_model_after_the_cap(monkeypatch):
    stub = StubModel(AIMessage(content="should not be used"))
    monkeypatch.setattr(loop, "llm", stub)
    meter = UsageMeter()
    meter.add_llm(
        model=settings.LLM,
        input_tokens=1,
        output_tokens=1,
        units=settings.MAX_TURN_CREDIT_UNITS,
    )

    result = await loop.llm_node(
        _state(), FakeRuntime(AgentContext(meter=meter))
    )

    assert stub.calls == 0
    assert "usage limit" in result["messages"][0].content
    assert meter.total_units == settings.MAX_TURN_CREDIT_UNITS


async def test_a_successful_web_search_adds_the_flat_charge():
    meter = UsageMeter()
    runtime = FakeRuntime(
        AgentContext(user_id=uuid.uuid4(), meter=meter)
    )

    async def fake_search(**_kwargs):
        return {"status": "empty", "tool": "web_search", "reason": "no_results", "message": "none"}

    state = {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[{"name": "web_search", "args": {"query": "news"}, "id": "c1"}],
            )
        ]
    }

    with patch.object(loop, "TOOLS_MAP", {"web_search": fake_search}):
        await loop.tool_executor(state, runtime)

    assert [charge.name for charge in meter.flat_charges] == ["web_search"]
    assert meter.total_units == settings.WEB_SEARCH_CREDIT_UNITS


async def test_a_failed_web_search_is_not_charged():
    meter = UsageMeter()
    runtime = FakeRuntime(
        AgentContext(user_id=uuid.uuid4(), meter=meter)
    )

    async def failing_search(**_kwargs):
        return {"status": "error", "tool": "web_search", "message": "unavailable"}

    state = {
        "messages": [
            AIMessage(
                content="",
                tool_calls=[{"name": "web_search", "args": {"query": "news"}, "id": "c1"}],
            )
        ]
    }

    with patch.object(loop, "TOOLS_MAP", {"web_search": failing_search}):
        await loop.tool_executor(state, runtime)

    assert meter.flat_charges == []
