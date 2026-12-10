"""Every write endpoint commits before returning; get_db only cleans up."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from fastapi import FastAPI, HTTPException, Request

import db.database as database
from api.v1.endpoints.chat import delete_session, rename_session
from api.v1.endpoints.documents import delete_document
from db import ChatSession, Document
from schemas import ChatSessionUpdateSchema
from tests.support import FakeCheckpointer, FakeDB, FakeResult, make_user


class SessionSpy:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0
        self.closes = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1

    async def close(self) -> None:
        self.closes += 1


class SessionFactory:
    def __init__(self, session: SessionSpy) -> None:
        self.session = session

    def __call__(self) -> SessionFactory:
        return self

    async def __aenter__(self) -> SessionSpy:
        return self.session

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        return False


async def test_get_db_never_commits_on_success(monkeypatch):
    session = SessionSpy()
    monkeypatch.setattr(database, "AsyncSessionLocal", SessionFactory(session))

    generator = database.get_db()
    yielded = await anext(generator)
    assert yielded is session
    await generator.aclose()

    assert session.commits == 0
    assert session.closes == 1


async def test_get_db_rolls_back_and_closes_on_failure(monkeypatch):
    session = SessionSpy()
    monkeypatch.setattr(database, "AsyncSessionLocal", SessionFactory(session))

    generator = database.get_db()
    await anext(generator)
    with pytest.raises(RuntimeError):
        await generator.athrow(RuntimeError("request failed"))

    assert session.commits == 0
    assert session.rollbacks == 1
    assert session.closes == 1


def _request_with_checkpointer() -> Request:
    app = FastAPI()
    app.state.checkpointer = FakeCheckpointer()
    scope = {
        "type": "http",
        "method": "DELETE",
        "path": "/chat/sessions/x",
        "scheme": "http",
        "server": ("testserver", 80),
        "headers": [],
        "query_string": b"",
        "root_path": "",
        "http_version": "1.1",
        "app": app,
    }
    return Request(scope)


async def test_renaming_a_session_commits_before_returning():
    user = make_user()
    chat_session = ChatSession(id=uuid.uuid4(), user_id=user.id, title="Old")
    db = FakeDB(lambda statement: FakeResult([chat_session]))

    returned = await rename_session(
        chat_session.id,
        ChatSessionUpdateSchema(title="New"),
        current_user=user,
        db=db,
    )

    assert returned.title == "New"
    assert db.commits == 1


async def test_deleting_a_session_commits_before_returning():
    user = make_user()
    chat_session = ChatSession(id=uuid.uuid4(), user_id=user.id, title="Old")
    db = FakeDB(lambda statement: FakeResult([chat_session]))
    request = _request_with_checkpointer()

    await delete_session(chat_session.id, request, current_user=user, db=db)

    assert db.deleted == [chat_session]
    assert db.commits == 1
    assert request.app.state.checkpointer.deleted_threads == [str(chat_session.id)]


async def test_deleting_a_missing_session_leaves_the_checkpoint_thread_alone():
    user = make_user()
    session_id = uuid.uuid4()
    db = FakeDB(lambda statement: FakeResult([]))
    request = _request_with_checkpointer()

    with pytest.raises(HTTPException) as raised:
        await delete_session(session_id, request, current_user=user, db=db)

    assert raised.value.status_code == 404
    assert request.app.state.checkpointer.deleted_threads == []
    assert db.deleted == []
    assert db.commits == 0


async def test_deleting_a_document_commits_before_cleanup(monkeypatch):
    user = make_user()
    document = Document(
        id=uuid.uuid4(),
        user_id=user.id,
        filename="report.pdf",
        file_type="pdf",
        status="COMPLETED",
        created_at=datetime.now(UTC),
        updated_at=datetime.now(UTC),
    )
    db = FakeDB(lambda statement: FakeResult([document]))
    cleanup_calls: list[tuple[uuid.UUID, str]] = []

    def cleanup(document_id, filename):
        cleanup_calls.append((document_id, filename))

    monkeypatch.setattr(
        "api.v1.endpoints.documents.ProcessFile.cleanup_document_files", cleanup
    )

    await delete_document(document.id, current_user=user, db=db)

    assert db.deleted == [document]
    assert db.commits == 1
    assert cleanup_calls == [(document.id, "report.pdf")]
