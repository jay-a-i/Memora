"""SSE keep-alive, disconnect and mid-stream failure behaviour."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from langchain_core.messages import AIMessage

from api.v1.endpoints import chat as chat_endpoints
from api.v1.utils.for_chat_api import _session_locks
from db import ChatSession
from schemas import ChatRequestSchema, MessageRole
from schemas.chat_schemas import ChatMessageInputSchema
from tests.support import make_user
from tests.test_chat_endpoints import ChatDB

KEEPALIVE = ": keep-alive\n\n"


@pytest.fixture(autouse=True)
def settle_without_the_real_database(monkeypatch):
    """These tests run the generator directly; settlement owns its own session."""

    async def fake_settle(*, user_id, units, ref, meta):
        return units, 1_000_000 - units

    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", fake_settle)


class StubGraph:
    """A graph whose stream can be slow, fail, or wait forever."""

    def __init__(
        self,
        events: list[tuple[str, object]],
        *,
        delay: float = 0.0,
        error: Exception | None = None,
    ) -> None:
        self.events = events
        self.delay = delay
        self.error = error
        self.started = asyncio.Event()
        self.closed = asyncio.Event()

    async def aget_state(self, _config):
        return SimpleNamespace(values={"messages": []}, next=())

    async def astream(self, *_args, **_kwargs):
        self.started.set()
        try:
            for event in self.events:
                if self.delay:
                    await asyncio.sleep(self.delay)
                yield event
            if self.error is not None:
                raise self.error
        finally:
            self.closed.set()


def _request(graph: StubGraph):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(graph=graph)))


def _payload(session: ChatSession, turn_id: str) -> ChatRequestSchema:
    return ChatRequestSchema(
        session_id=str(session.id),
        turn_id=turn_id,
        messages=[ChatMessageInputSchema(role=MessageRole.USER, content="Hello")],
    )


def _start(user):
    db = ChatDB(user)
    session = ChatSession(
        id=uuid.uuid4(),
        user_id=user.id,
        title="Test",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db.sessions.append(session)
    return db, session


def _events(frames: list[str]) -> list[dict]:
    events: list[dict] = []
    for frame in frames:
        if frame.startswith(":"):
            continue
        if not frame.startswith("data: "):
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


async def test_keepalive_frames_do_not_cancel_a_slow_agent(monkeypatch):
    monkeypatch.setattr(chat_endpoints.settings, "SSE_KEEPALIVE_SECONDS", 0.01)
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    graph = StubGraph([("messages", AIMessage(content="slow answer"))], delay=0.05)

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )

    frames = await _consume(response)

    assert frames.count(KEEPALIVE) >= 1
    events = _events(frames)
    assert {event["type"] for event in events} == {"chunk", "done"}
    assert any(event.get("content") == "slow answer" for event in events)
    assert frames[-1] == "data: [DONE]\n\n"
    # The graph completed normally; the keep-alive timeout never cancelled it.
    assert graph.started.is_set()
    assert graph.closed.is_set()


async def test_client_disconnect_cancels_and_awaits_the_producer(monkeypatch):
    monkeypatch.setattr(chat_endpoints.settings, "SSE_KEEPALIVE_SECONDS", 0.01)
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    graph = StubGraph([("messages", AIMessage(content="never sent"))], delay=10)
    key = str(session.id)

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
    await asyncio.wait_for(graph.started.wait(), timeout=2)
    task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await task

    await asyncio.wait_for(graph.closed.wait(), timeout=2)
    assert db.rollbacks >= 1
    assert key not in _session_locks


async def test_agent_error_mid_stream_is_generic_and_releases_the_lock(monkeypatch):
    monkeypatch.setattr(chat_endpoints.settings, "SSE_KEEPALIVE_SECONDS", 0.01)
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    graph = StubGraph(
        [("messages", AIMessage(content="partial answer"))],
        delay=0.02,
        error=RuntimeError("provider secret sk-should-not-leak"),
    )
    key = str(session.id)

    response = await chat_endpoints.chat_stream(
        payload=_payload(session, str(uuid.uuid4())),
        request=_request(graph),
        current_user=user,
        db_session=db,
    )

    frames = await _consume(response)
    events = _events(frames)

    assert any(event.get("content") == "partial answer" for event in events)
    errors = [event for event in events if event["type"] == "error"]
    assert len(errors) == 1
    assert "secret" not in errors[0]["message"].lower()
    assert "sk-should-not-leak" not in frames[-2]
    assert frames[-1] == "data: [DONE]\n\n"
    assert db.rollbacks >= 1
    assert key not in _session_locks
