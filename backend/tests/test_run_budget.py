"""Per-run credit budgets: reservation accounting at the chat gate.

A run reserves ``min(MAX_TURN_CREDIT_UNITS, available)`` units before it
starts, so concurrent runs cannot both draw on the same balance and one turn
can overshoot its budget by at most one model call.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from langchain_core.messages import AIMessage

import agent._loop as loop
from agent.state import AgentContext
from api.v1.endpoints import chat as chat_endpoints
from api.v1.utils.for_chat_api import _session_locks
from core import settings
from db import ChatMessage
from services.metering import UsageMeter
from services.run_limits import RunLimiter, run_limiter
from tests.support import make_user
from tests.test_chat_credits import (
    SettlementRecorder,
    StubGraph,
    _consume,
    _events,
    _payload,
    _request,
    _start,
)
from tests.test_llm_metering import FakeRuntime, StubModel, _state


@pytest.fixture(autouse=True)
def clean_process_state():
    _session_locks.clear()
    run_limiter._active.clear()
    getattr(run_limiter, "_reserved", {}).clear()
    yield
    _session_locks.clear()
    run_limiter._active.clear()
    getattr(run_limiter, "_reserved", {}).clear()


def test_run_limiter_tracks_reservations_per_user():
    limiter = RunLimiter(limit=2)
    user, other = uuid.uuid4(), uuid.uuid4()

    limiter.reserve(user, 30_000)
    limiter.reserve(user, 20_000)
    limiter.reserve(other, 5_000)

    assert limiter.reserved_for(user) == 50_000
    assert limiter.reserved_for(other) == 5_000

    limiter.release_reservation(user, 30_000)
    assert limiter.reserved_for(user) == 20_000

    limiter.release_reservation(user, 20_000)
    limiter.release_reservation(user, 20_000)  # underflow is clamped, not negative
    assert limiter.reserved_for(user) == 0


async def test_llm_node_stops_at_the_run_budget_not_the_global_cap(monkeypatch):
    stub = StubModel(AIMessage(content="should not be used"))
    monkeypatch.setattr(loop, "llm", stub)
    meter = UsageMeter(budget_units=10)
    meter.add_llm(model=settings.LLM, input_tokens=1, output_tokens=1, units=10)

    result = await loop.llm_node(_state(), FakeRuntime(AgentContext(meter=meter)))

    assert stub.calls == 0
    content = result["messages"][0].content
    assert "credits available" in content


async def test_a_minimum_balance_run_gets_a_small_budget_and_reserves_it(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user, balance=settings.MIN_CREDIT_UNITS_TO_START)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    observed = {}

    def on_start(context) -> None:
        observed["budget"] = context.meter.budget_units
        observed["reserved_during_run"] = run_limiter.reserved_for(user.id)

    graph = StubGraph([("messages", AIMessage(content="answer"))], on_start=on_start)
    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    await _consume(response)

    assert observed["budget"] == settings.MIN_CREDIT_UNITS_TO_START
    assert observed["reserved_during_run"] == settings.MIN_CREDIT_UNITS_TO_START
    assert run_limiter.reserved_for(user.id) == 0
    assert run_limiter.active_for(user.id) == 0


async def test_two_concurrent_runs_share_one_balance(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    balance = 30_000
    db, session = _start(user, balance=balance)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    first_graph = StubGraph([("messages", AIMessage(content="slow"))], delay=10)
    first = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(first_graph),
        current_user=user,
        db_session=db,
    )

    async def consume() -> None:
        async for _frame in first.body_iterator:
            pass

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(first_graph.started.wait(), timeout=2)
        assert run_limiter.reserved_for(user.id) == balance

        # A second run on another session sees the same balance minus the
        # first run's reservation: nothing left, so 402 with available_units.
        db2, session2 = _start(user, balance=balance)
        second_graph = StubGraph([("messages", AIMessage(content="no"))])
        second = await chat_endpoints.chat_stream(
            payload=_payload(session2, str(uuid.uuid4())),
            request=_request(second_graph),
            current_user=user,
            db_session=db2,
        )

        assert second.status_code == 402
        body = json.loads(second.body)
        assert body["available_units"] == 0
        assert second_graph.started.is_set() is False
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    # Cancellation also releases the reservation.
    assert run_limiter.reserved_for(user.id) == 0
    assert run_limiter.active_for(user.id) == 0


async def test_reservation_is_released_when_the_run_errors(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    graph = StubGraph([], error=RuntimeError("provider failed"))

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    await _consume(response)

    assert run_limiter.reserved_for(user.id) == 0
    assert run_limiter.active_for(user.id) == 0


async def test_402_429_and_409_early_exits_reserve_nothing(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    recorder_db, _session = _start(user)
    recorder = SettlementRecorder(recorder_db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    # 402: balance below the minimum, and the payload reports what is available.
    db, session = _start(user, balance=100)
    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(StubGraph([])),
        current_user=user,
        db_session=db,
    )
    assert response.status_code == 402
    assert json.loads(response.body)["available_units"] == 100
    assert run_limiter.reserved_for(user.id) == 0

    # 429: no free run slot.
    monkeypatch.setattr(chat_endpoints.settings, "MAX_CONCURRENT_RUNS_PER_USER", 1)
    assert run_limiter.try_acquire(user.id)
    try:
        db, session = _start(user)
        response = await chat_endpoints.chat_stream(
            payload=_payload(session, str(uuid.uuid4())),
            request=_request(StubGraph([])),
            current_user=user,
            db_session=db,
        )
        assert response.status_code == 429
        assert run_limiter.reserved_for(user.id) == 0
    finally:
        run_limiter.release(user.id)

    # 409: turn_id reused with different content is rejected before the gate.
    db, session = _start(user)
    turn_id = str(uuid.uuid4())
    db.messages.append(
        ChatMessage(
            id=uuid.uuid4(),
            session_id=session.id,
            role="user",
            content="original question",
            turn_id=turn_id,
            seq=1,
        )
    )
    with pytest.raises(HTTPException) as excinfo:
        await chat_endpoints.chat_stream(
            payload=_payload(session, turn_id, content="different question"),
            request=_request(StubGraph([])),
            current_user=user,
            db_session=db,
        )
    assert excinfo.value.status_code == 409
    assert run_limiter.reserved_for(user.id) == 0
    assert run_limiter.active_for(user.id) == 0


async def test_a_replay_reserves_nothing(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user, balance=0)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    reserve_calls: list[tuple] = []
    original_reserve = run_limiter.reserve

    def spy_reserve(user_id, units):
        reserve_calls.append((user_id, units))
        return original_reserve(user_id, units)

    monkeypatch.setattr(run_limiter, "reserve", spy_reserve)
    turn_id = str(uuid.uuid4())
    db.messages.extend(
        [
            ChatMessage(
                id=uuid.uuid4(),
                session_id=session.id,
                role="user",
                content="What is 2+2?",
                turn_id=turn_id,
                seq=1,
            ),
            ChatMessage(
                id=uuid.uuid4(),
                session_id=session.id,
                role="assistant",
                content="2+2=4",
                turn_id=turn_id,
                seq=2,
            ),
        ]
    )
    graph = StubGraph([])

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, turn_id, content="What is 2+2?"),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)

    assert graph.started.is_set() is False
    assert reserve_calls == []
    assert run_limiter.reserved_for(user.id) == 0
    assert any(event.get("content") == "2+2=4" for event in _events(frames))
