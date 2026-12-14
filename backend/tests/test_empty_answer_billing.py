"""Empty answers are waived, not billed — but leave an audit row.

When the agent returns an empty final answer the client retries with the
same turn_id; charging the failed attempt would bill one logical turn twice.
The run settles at zero units with one ``waived=empty_answer`` ledger row.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from langchain_core.messages import AIMessage

from api.v1.endpoints import chat as chat_endpoints
from api.v1.utils.for_chat_api import _session_locks
from services.credits import settle_usage
from services.run_limits import run_limiter
from tests.support import make_user
from tests.test_chat_credits import (
    SettlementRecorder,
    StubGraph,
    _charge,
    _consume,
    _events,
    _payload,
    _request,
    _start,
)
from tests.test_ingestion import SessionController


@pytest.fixture(autouse=True)
def clean_process_state():
    _session_locks.clear()
    run_limiter._active.clear()
    getattr(run_limiter, "_reserved", {}).clear()
    yield
    _session_locks.clear()
    run_limiter._active.clear()
    getattr(run_limiter, "_reserved", {}).clear()


async def test_empty_answer_settles_zero_with_the_waived_reason(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)

    # The model spends units but the final segment is empty.
    graph = StubGraph([], on_start=lambda context: _charge(context, 50))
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
    call = recorder.calls[0]
    assert call["units"] == 0
    assert call["meta"]["waived"] == "empty_answer"
    assert call["meta"]["usage"]["total_units"] == 50


async def test_successful_retry_after_empty_answer_charges_once(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db, session = _start(user)
    recorder = SettlementRecorder(db)
    monkeypatch.setattr(chat_endpoints, "_settle_in_new_session", recorder)
    turn_id = str(uuid.uuid4())

    empty_graph = StubGraph([], on_start=lambda context: _charge(context, 50))
    first = await chat_endpoints.chat_stream(
        payload=_payload(session, turn_id),
        request=_request(empty_graph),
        current_user=user,
        db_session=db,
    )
    await _consume(first)

    good_graph = StubGraph(
        [("messages", AIMessage(content="the real answer"))],
        on_start=lambda context: _charge(context, 5),
    )
    second = await chat_endpoints.chat_stream(
        payload=_payload(session, turn_id),
        request=_request(good_graph),
        current_user=user,
        db_session=db,
    )
    frames = await _consume(second)

    assert any(event.get("content") == "the real answer" for event in _events(frames))
    assert [call["units"] for call in recorder.calls] == [0, 5]
    assert recorder.calls[0]["meta"]["waived"] == "empty_answer"
    assert "waived" not in recorder.calls[1]["meta"]


async def test_zero_settle_with_write_zero_row_writes_one_audit_row():
    controller = SessionController()
    user_id = uuid.uuid4()
    controller.credit_balance = 1_000

    async with controller.factory() as db:
        charged = await settle_usage(
            db,
            user_id,
            0,
            "sess:turn:run",
            {"waived": "empty_answer", "usage": {"total_units": 50}},
            write_zero_row=True,
        )
    assert charged == 0
    assert controller.credit_balance == 1_000
    assert len(controller.ledger) == 1
    entry = controller.ledger[0]
    assert entry.kind == "usage"
    assert entry.amount == 0
    assert entry.meta_["waived"] == "empty_answer"
    assert entry.meta_["usage"] == {"total_units": 50}

    # The same ref again is idempotent: still exactly one audit row.
    async with controller.factory() as db:
        charged = await settle_usage(
            db, user_id, 0, "sess:turn:run", {"waived": "empty_answer"},
            write_zero_row=True,
        )
    assert charged == 0
    assert len(controller.ledger) == 1
