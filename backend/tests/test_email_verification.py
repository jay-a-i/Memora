"""Email verification is enforced on spend-bearing endpoints."""

from __future__ import annotations

import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi import status as http_status

from api.v1.dependencies import EMAIL_NOT_VERIFIED_CODE, get_current_user, get_verified_user
from api.v1.endpoints import chat as chat_endpoints
from api.v1.endpoints import documents as document_endpoints
from db import ChatSession, get_db
from tests.support import FakeDB, make_user


class SessionDB(FakeDB):
    """Applies the Python-side defaults a real INSERT would produce."""

    def add(self, obj):
        super().add(obj)
        if isinstance(obj, ChatSession):
            if obj.id is None:
                obj.id = uuid.uuid4()
            now = datetime.now(UTC)
            if obj.created_at is None:
                obj.created_at = now
            if obj.updated_at is None:
                obj.updated_at = now


@pytest.fixture
def unverified_user():
    return make_user(email_verified_at=None)


@pytest.fixture
def verified_user():
    return make_user(email_verified_at=datetime.now(UTC))


@asynccontextmanager
async def client_for(user, db: FakeDB | None = None):
    app = FastAPI()
    app.include_router(chat_endpoints.router, prefix="/chat")
    app.include_router(document_endpoints.router, prefix="/documents")
    app.state.checkpointer = None

    database = db or SessionDB()

    async def override_get_db():
        yield database

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = lambda: user

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


async def test_get_verified_user_rejects_an_unverified_account(unverified_user):
    with pytest.raises(HTTPException) as raised:
        await get_verified_user(unverified_user)

    assert raised.value.status_code == http_status.HTTP_403_FORBIDDEN
    assert raised.value.detail == {
        "code": EMAIL_NOT_VERIFIED_CODE,
        "message": "Verify your email address to use this feature.",
    }


async def test_get_verified_user_returns_a_verified_account(verified_user):
    assert await get_verified_user(verified_user) is verified_user


async def test_creating_a_session_requires_verification(unverified_user):
    async with client_for(unverified_user) as client:
        response = await client.post("/chat/sessions", json={"title": "Blocked"})

    assert response.status_code == http_status.HTTP_403_FORBIDDEN
    assert response.json()["detail"]["code"] == EMAIL_NOT_VERIFIED_CODE


async def test_chat_stream_requires_verification(unverified_user):
    body = {
        "session_id": str(uuid.uuid4()),
        "turn_id": str(uuid.uuid4()),
        "messages": [{"role": "user", "content": "hello"}],
    }

    async with client_for(unverified_user) as client:
        response = await client.post("/chat/stream", json=body)

    assert response.status_code == http_status.HTTP_403_FORBIDDEN
    assert response.json()["detail"]["code"] == EMAIL_NOT_VERIFIED_CODE


async def test_upload_requires_verification(unverified_user):
    async with client_for(unverified_user) as client:
        response = await client.post(
            "/documents/upload",
            files={"file": ("report.txt", b"hello", "text/plain")},
        )

    assert response.status_code == http_status.HTTP_403_FORBIDDEN
    assert response.json()["detail"]["code"] == EMAIL_NOT_VERIFIED_CODE


async def test_verified_account_can_create_a_session(verified_user):
    db = SessionDB()

    async with client_for(verified_user, db) as client:
        response = await client.post("/chat/sessions", json={"title": "Allowed"})

    assert response.status_code == http_status.HTTP_201_CREATED
    assert response.json()["title"] == "Allowed"
    assert len(db.added) == 1
    assert db.commits == 1
