"""Credit gates, settlement and the ``done.usage`` extension on /chat/stream.

These tests run the endpoint directly (like the keep-alive tests) with a stub
graph. The ledger itself is exercised by the integration tests; here the
settlement helper is replaced so we can assert exactly what would be charged.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import openai
import pytest
from langchain_core.messages import AIMessage, HumanMessage

import agent._loop as loop
from api.v1.endpoints import chat as chat_endpoints
from api.v1.utils.for_chat_api import _session_locks
from db import ChatMessage, ChatSession
from schemas import ChatRequestSchema, MessageRole
from schemas.chat_schemas import ChatMessageInputSchema
from services.run_limits import run_limiter
from tests.support import make_user
from tests.test_chat_endpoints import ChatDB

KEEPALIVE = ": keep-alive\n\n"


@pytest.fixture(autouse=True)
def clean_process_state():
    _session_locks.clear()
    run_limiter._active.clear()
    yield
    _session_locks.clear()
    run_limiter._active.clear()


class SettlementRecorder:
    def __init__(self, db: ChatDB) -> None:
        self.db = db
        self.calls: list[dict] = []
        self.finished = asyncio.Event()

    async def __call__(self, *, user_id, units, ref, meta):
        self.calls.append({"user_id": user_id, "units": units, "ref": ref, "meta": meta})
        self.finished.set()
        return units, max(0, self.db.credit_balance - units)


class StubGraph:
    def __init__(
        self,
        events: list[tuple[str, object]] | None = None,
        *,
        error: Exception | None = None,
        delay: float = 0.0,
        on_start=None,
    ) -> None:
        self.events = events or []
        self.error = error
        self.delay = delay
        self.on_start = on_start
        self.started = asyncio.Event()
        self.finished = asyncio.Event()

    async def aget_state(self, _config):
        return SimpleNamespace(values={"messages": []}, next=())

    async def astream(self, *_args, context=None, **_kwargs):
        self.started.set()
        if self.on_start is not None:
            self.on_start(context)
        try:
            for event in self.events:
                if self.delay:
                    await asyncio.sleep(self.delay)
                yield event
            if self.error is not None:
                raise self.error
        finally:
            self.finished.set()


def _request(graph: StubGraph):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(graph=graph)))


def _start(user, *, balance: int = 1_000_000, session_id=None):
    db = ChatDB(user, credit_balance=balance)
    session = ChatSession(
        id=session_id or uuid.uuid4(),
        user_id=user.id,
        title="Test",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db.sessions.append(session)
    return db, session


def _payload(session: ChatSession, turn_id: str, content: str = "Hello") -> ChatRequestSchema:
    return ChatRequestSchema(
        session_id=str(session.id),
        turn_id=turn_id,
        messages=[ChatMessageInputSchema(role=MessageRole.USER, content=content)],
    )


def _events(frames: list[str]) -> list[dict]:
    events: list[dict] = []
    for frame in frames:
        if frame.startswith(":") or not frame.startswith("data: "):
            continue
        payload = frame[len("data: ") :].strip()
        if payload == "[DONE]":
            continue
        events.append(json.loads(payload))
    return events


async def _consume(response) -> list[str]:
    frames: list[str] = []
    async for frame in response.body_iterator:
        frames.append(frame)
    return frames


def _charge(context, units: int = 2) -> None:
    context.meter.add_llm(
        model="test/llm", input_tokens=10, output_tokens=5, units=units
    )


async def test_low_balance_returns_402_before_the_graph_starts(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user, balance=0)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    graph = StubGraph([("messages", AIMessage(content="no"))])

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )

    assert response.status_code == 402
    body = json.loads(response.body)
    assert body["detail"] == "Insufficient credits"
    assert body["balance"] == "0"
    assert graph.started.is_set() is False
    assert recorder.calls == []
    assert run_limiter.active_for(user.id) == 0
    # The gate runs before the turn is claimed, so the question stays
    # submittable after the user tops up instead of becoming an unfinished run.
    assert not any(
        "insert into chat_messages" in str(statement).lower()
        for statement in db.statements
    )


async def test_the_per_user_concurrency_limit_returns_429(monkeypatch):
    monkeypatch.setattr(chat_endpoints.settings, "MAX_CONCURRENT_RUNS_PER_USER", 1)
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    graph = StubGraph([("messages", AIMessage(content="no"))])
    assert run_limiter.try_acquire(user.id)

    try:
        response = await chat_endpoints.chat_stream(
            payload=_payload(session, str(uuid.uuid4())),
            request=_request(graph),
            current_user=user,
            db_session=db,
        )
    finally:
        run_limiter.release(user.id)

    assert response.status_code == 429
    assert graph.started.is_set() is False
    # The limiter rejects before the turn is claimed, so nothing is left
    # unfinished and the question can be retried after a slot frees up.
    assert not any(
        "insert into chat_messages" in str(statement).lower()
        for statement in db.statements
    )


async def test_a_normal_turn_sums_calls_and_reports_usage(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    def two_calls(context) -> None:
        _charge(context, 2)
        _charge(context, 3)

    graph = StubGraph([("messages", AIMessage(content="answer"))], on_start=two_calls)
    turn_id = str(uuid.uuid4())

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, turn_id),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)
    events = _events(frames)

    assert len(recorder.calls) == 1
    call = recorder.calls[0]
    assert call["units"] == 5
    assert call["ref"].startswith(f"{session.id}:{turn_id}:")
    assert len(call["meta"]["usage"]["llm"]) == 2

    done = next(event for event in events if event["type"] == "done")
    assert done["usage"] == {"credits_charged": "0.0005", "balance": "99.9995"}
    assert run_limiter.active_for(user.id) == 0


async def test_a_notice_event_is_streamed_and_stored_with_the_answer(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    stored = {}

    async def fake_store(_db, _session_id, _turn_id, content, *, sources=None):
        stored["content"] = content

    monkeypatch.setattr(chat_endpoints, "_store_assistant_turn", fake_store)
    graph = StubGraph(
        [
            ("messages", AIMessage(content="partial")),
            ("custom", {"type": "notice", "message": "\n\n[cut off]"}),
        ]
    )

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)
    events = _events(frames)

    chunks = [event["content"] for event in events if event["type"] == "chunk"]
    assert "partial" in chunks
    assert "\n\n[cut off]" in chunks
    assert stored["content"] == "partial\n\n[cut off]"


async def test_a_replay_is_allowed_at_zero_balance_and_writes_no_charge(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user, balance=0)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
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
    graph = StubGraph([], on_start=_charge)

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, turn_id, content="What is 2+2?"),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)
    events = _events(frames)

    assert graph.started.is_set() is False
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["units"] == 0
    assert any(event.get("content") == "2+2=4" for event in events)
    done = next(event for event in events if event["type"] == "done")
    assert done["usage"] == {"credits_charged": "0", "balance": "0"}


async def test_a_client_disconnect_after_text_bills_the_estimate(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    captured = {}

    def begin_call(context) -> None:
        captured["context"] = context
        context.meter.begin_call(1000)

    graph = StubGraph(
        [
            ("messages", AIMessage(content="late")),
            # Keeps the graph silent after the first chunk, so the test can
            # disconnect while the stream is still open.
            ("messages", AIMessage(content="more")),
        ],
        delay=1,
        on_start=begin_call,
    )

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )

    async def consume() -> None:
        async for _frame in response.body_iterator:
            pass

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(graph.started.wait(), timeout=2)

        async def wait_for_streamed_text() -> None:
            while captured["context"].meter.streamed_chars == 0:
                await asyncio.sleep(0.01)

        await asyncio.wait_for(wait_for_streamed_text(), timeout=3)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    await asyncio.wait_for(recorder.finished.wait(), timeout=2)
    assert len(recorder.calls) == 1
    # 1000 prompt tokens at $1/M plus 1 streamed output token at $2/M.
    assert recorder.calls[0]["units"] == 1_002
    assert recorder.calls[0]["meta"]["usage"]["llm"][0]["estimated"] is True
    assert db.rollbacks >= 1
    assert run_limiter.active_for(user.id) == 0


async def test_a_client_disconnect_before_text_bills_nothing(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    def begin_call(context) -> None:
        context.meter.begin_call(3000)

    # The event is delayed so the test disconnects before any text arrives.
    graph = StubGraph(
        [("messages", AIMessage(content="late"))], delay=10, on_start=begin_call
    )

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )

    async def consume() -> None:
        async for _frame in response.body_iterator:
            pass

    task = asyncio.create_task(consume())
    try:
        await asyncio.wait_for(graph.started.wait(), timeout=2)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    await asyncio.wait_for(recorder.finished.wait(), timeout=2)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["units"] == 0
    assert recorder.calls[0]["meta"]["usage"]["llm"] == []
    assert db.rollbacks >= 1
    assert run_limiter.active_for(user.id) == 0


async def test_an_error_mid_run_still_settles(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    def first_call_then_fail(context) -> None:
        _charge(context, 2)
        context.meter.begin_call(3000)

    graph = StubGraph(
        [],
        error=RuntimeError("provider failed"),
        on_start=first_call_then_fail,
    )

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)
    events = _events(frames)

    assert any(event["type"] == "error" for event in events)
    assert len(recorder.calls) == 1
    # Only the completed first call is billed; the failed second call is free.
    assert recorder.calls[0]["units"] == 2
    assert len(recorder.calls[0]["meta"]["usage"]["llm"]) == 1
    assert run_limiter.active_for(user.id) == 0


async def test_a_provider_error_before_any_text_settles_zero(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    def fail_first_call(context) -> None:
        context.meter.begin_call(3000)
        raise RuntimeError("provider failed")

    graph = StubGraph([], on_start=fail_first_call)

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)
    events = _events(frames)

    assert any(event["type"] == "error" for event in events)
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["units"] == 0
    assert recorder.calls[0]["meta"]["usage"]["llm"] == []
    assert run_limiter.active_for(user.id) == 0


class FailingLlmGraph:
    """Runs the real llm_node so its provider-error path is exercised."""

    def __init__(self, error: Exception) -> None:
        self.error = error

    async def aget_state(self, _config):
        return SimpleNamespace(values={"messages": []}, next=())

    async def astream(self, *_args, context=None, **_kwargs):
        runtime = SimpleNamespace(
            context=context,
            stream_writer=lambda _event: None,
        )
        await loop.llm_node(
            {"messages": [HumanMessage(content="Hello")]},
            runtime,
        )
        if False:
            yield None


async def test_openrouter_no_provider_error_is_generic_and_free(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    request = httpx.Request(
        "POST", "https://openrouter.ai/api/v1/chat/completions"
    )
    response = httpx.Response(
        404,
        request=request,
        json={
            "error": {
                "message": (
                    "No endpoints found that satisfy your provider preferences"
                ),
                "code": 404,
            }
        },
    )
    error = openai.NotFoundError(
        "Error code: 404 - No endpoints found that satisfy your provider preferences",
        response=response,
        body=response.json(),
    )

    class NoProviderModel:
        async def ainvoke(self, _messages, **_kwargs):
            raise error

    monkeypatch.setattr(loop, "llm", NoProviderModel())
    graph = FailingLlmGraph(error)

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(response)
    events = _events(frames)

    errors = [event for event in events if event["type"] == "error"]
    assert len(errors) == 1
    assert errors[0]["message"] == (
        "An internal error occurred while processing this request."
    )
    assert all("No endpoints" not in frame for frame in frames)
    assert all(event["type"] != "chunk" for event in events)
    assert frames[-1] == "data: [DONE]\n\n"
    assert len(recorder.calls) == 1
    assert recorder.calls[0]["units"] == 0
    assert recorder.calls[0]["meta"]["usage"]["llm"] == []
    assert db.rollbacks >= 1
    assert run_limiter.active_for(user.id) == 0
