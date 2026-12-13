from __future__ import annotations

import logging
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI

from api.v1.endpoints import auth as auth_endpoints
from db import AuthToken, AuthTokenPurpose, ChatSession, User, UserSession, get_db
from tests.support import FakeCheckpointer, FakeDB, FakeResult, make_session, make_user


class EndpointDB(FakeDB):
    """Interprets the handful of statements the auth endpoints execute."""

    def __init__(self, user: User) -> None:
        super().__init__(self._route)
        self.user = user
        self.sessions: list[UserSession] = []
        self.tokens: list[AuthToken] = []
        self.chat_session_ids: list[uuid.UUID] = []
        self.get_result = user

    def add(self, obj):
        super().add(obj)
        if isinstance(obj, UserSession):
            self.sessions.append(obj)
        elif isinstance(obj, AuthToken):
            self.tokens.append(obj)

    async def commit(self):
        for obj in self.added:
            if isinstance(obj, User):
                if obj.id is None:
                    obj.id = uuid.uuid4()
                if obj.role is None:
                    obj.role = "user"
            if isinstance(obj, (UserSession, AuthToken)) and obj.id is None:
                obj.id = uuid.uuid4()
        if isinstance(self.user, User) and self.user.id is None:
            self.user.id = uuid.uuid4()
        if isinstance(self.user, User) and self.user.role is None:
            self.user.role = "user"
        await super().commit()

    async def refresh(self, obj):
        if isinstance(obj, User) and obj.id is None:
            obj.id = uuid.uuid4()
        await super().refresh(obj)

    def _route(self, statement) -> FakeResult:
        sql = str(statement).lower()
        params = statement.compile().params
        now = datetime.now(UTC)

        if "join user_sessions" in sql:
            digest = next(
                (value for value in params.values() if isinstance(value, str) and len(value) == 64),
                None,
            )
            for session in self.sessions:
                if (
                    session.token_hash == digest
                    and session.revoked_at is None
                    and session.expires_at > now
                ):
                    return FakeResult([(self.user, session)])
            return FakeResult([])

        if "from auth_tokens" in sql:
            purposes = {purpose.value for purpose in AuthTokenPurpose}
            purpose = next(
                (value for value in params.values() if value in purposes),
                None,
            )
            if statement._for_update_arg is not None:
                digest = next(
                    (
                        value
                        for value in params.values()
                        if isinstance(value, str) and len(value) == 64
                    ),
                    None,
                )
                matches = [
                    token
                    for token in self.tokens
                    if token.token_hash == digest
                    and token.purpose == purpose
                    and token.used_at is None
                    and token.expires_at > now
                ]
                return FakeResult(matches[:1])

            return FakeResult(
                [
                    token
                    for token in self.tokens
                    if token.purpose == purpose and token.used_at is None
                ]
            )

        if "from chat_sessions" in sql:
            return FakeResult(self.chat_session_ids)

        if "from users" in sql:
            candidate = next(
                (value for value in params.values() if isinstance(value, str)),
                None,
            )
            if candidate in (self.user.username, self.user.email):
                return FakeResult([self.user])
            return FakeResult([])

        return FakeResult([])


class EmailRecorder:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def __call__(self, **kwargs) -> None:
        self.calls.append(kwargs)


@pytest.fixture(autouse=True)
def stub_email_rate_limit(monkeypatch):
    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(auth_endpoints, "check_email_rate_limit", noop)


@pytest.fixture
def email(monkeypatch) -> EmailRecorder:
    recorder = EmailRecorder()
    monkeypatch.setattr(auth_endpoints, "send_email", recorder)
    return recorder


@asynccontextmanager
async def client_for(db: EndpointDB, checkpointer: FakeCheckpointer | None = None):
    app = FastAPI()
    app.include_router(auth_endpoints.router, prefix="/auth")
    app.state.checkpointer = checkpointer or FakeCheckpointer()

    async def override_get_db():
        yield db

    app.dependency_overrides[get_db] = override_get_db
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://testserver",
    ) as client:
        yield client


async def test_login_with_username_sets_cookie_only(monkeypatch):
    password = "a-long-test-password"
    user = make_user(username="jdoe", email="jdoe@example.com")
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "verify_password", lambda *_: True)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/login",
            json={"username_or_email": "jdoe", "password": password},
        )

        assert response.status_code == 200
        body = response.json()
        assert "access_token" not in body
        assert body["user_metadata"]["username"] == "jdoe"
        cookie = response.headers["set-cookie"].lower()
        assert "memora_session=" in cookie
        assert "httponly" in cookie
        assert "samesite=lax" in cookie
        assert "secure" not in cookie

        me = await client.get("/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "jdoe"


async def test_login_with_email(monkeypatch):
    user = make_user(username="jdoe", email="jdoe@example.com")
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "verify_password", lambda *_: True)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/login",
            json={
                "username_or_email": "JDOE@EXAMPLE.COM",
                "password": "a-long-test-password",
            },
        )

        assert response.status_code == 200
        assert response.json()["user_metadata"]["email"] == "jdoe@example.com"


async def test_incorrect_credentials_are_401_and_do_not_set_cookie(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "verify_password", lambda *_: False)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/login",
            json={"username_or_email": "jdoe", "password": "wrong-password"},
        )

    assert response.status_code == 401
    assert "set-cookie" not in response.headers


async def test_unknown_account_is_401():
    user = make_user()
    db = EndpointDB(user)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/login",
            json={"username_or_email": "missing", "password": "a-long-test-password"},
        )

    assert response.status_code == 401


async def test_signup_returns_user_metadata_and_session_cookie(monkeypatch, email):
    user = make_user(username="newuser", email="new@example.com")
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "hash_password", lambda _: "hashed")

    async with client_for(db) as client:
        response = await client.post(
            "/auth/signup",
            json={
                "username": "newuser",
                "email": "new@example.com",
                "password": "a-long-test-password",
            },
        )

        assert response.status_code == 201
        body = response.json()
        assert "access_token" not in body
        assert body["user_metadata"]["username"] == "newuser"
        assert "memora_session=" in response.headers["set-cookie"].lower()
        assert email.calls and "verify-email?token=" in email.calls[0]["html"]


async def test_logout_revokes_the_current_session():
    user = make_user()
    db = EndpointDB(user)
    session = make_session(user, token="session-token")
    db.sessions.append(session)

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.post("/auth/logout")

    assert response.status_code == 204
    assert session.revoked_at is not None
    assert db.commits == 1
    assert "memora_session=" in response.headers["set-cookie"]


async def test_logout_all_revokes_every_session_and_clears_cookie():
    user = make_user()
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.post("/auth/logout-all")

    assert response.status_code == 204
    assert db.commits == 1
    assert "memora_session=" in response.headers["set-cookie"]


async def test_account_deletion_with_wrong_password_is_403_not_401(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))
    monkeypatch.setattr(auth_endpoints, "verify_password", lambda *_: False)

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.request(
            "DELETE",
            "/auth/account",
            json={"password": "wrong-password"},
        )

    assert response.status_code == 403
    assert db.deleted == []


async def test_account_deletion_with_correct_password_deletes_user(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))
    checkpointer = FakeCheckpointer()
    monkeypatch.setattr(auth_endpoints, "verify_password", lambda *_: True)
    monkeypatch.setattr(auth_endpoints, "hash_password", lambda _: "hashed")

    async with client_for(db, checkpointer) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.request(
            "DELETE",
            "/auth/account",
            json={"password": "a-long-test-password"},
        )

    assert response.status_code == 204
    assert db.deleted == [user]
    assert db.commits == 1


async def test_resend_verification_is_a_noop_for_verified_users(email, monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))

    async def fail_issue(*args, **kwargs):
        raise AssertionError("must not issue another verification token")

    monkeypatch.setattr(auth_endpoints, "issue_auth_token", fail_issue)

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.post("/auth/resend-verification")

    assert response.status_code == 200
    assert response.json()["message"] == "Email is already verified"
    assert email.calls == []
    assert db.tokens == []


async def test_signup_succeeds_when_the_verification_email_fails(monkeypatch):
    user = make_user(username="newuser", email="new@example.com")
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "hash_password", lambda _: "hashed")

    async def failing_send(**kwargs) -> bool:
        return False

    monkeypatch.setattr(auth_endpoints, "send_email", failing_send)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/signup",
            json={
                "username": "newuser",
                "email": "new@example.com",
                "password": "a-long-test-password",
            },
        )

    assert response.status_code == 201
    assert "memora_session=" in response.headers["set-cookie"].lower()


async def test_resend_verification_reports_a_generic_error_when_queueing_fails(monkeypatch):
    user = make_user(email_verified_at=None)
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))

    monkeypatch.setattr(auth_endpoints, "_queue_email", lambda *args, **kwargs: False)

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.post("/auth/resend-verification")

    assert response.status_code == 503
    assert response.headers["retry-after"] == "60"
    body = response.json()
    assert body["detail"] == (
        "Could not send the verification email right now. Please try again later."
    )
    assert "smtp" not in body["detail"].lower()


async def test_resend_verification_issues_a_token_for_unverified_users(email):
    user = make_user(email_verified_at=None)
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.post("/auth/resend-verification")

    assert response.status_code == 200
    assert len(db.tokens) == 1
    assert email.calls
    assert "verify-email?token=" in email.calls[0]["html"]


async def test_verify_email_persists_used_token_even_when_already_verified():
    user = make_user(email_verified_at=datetime.now(UTC))
    db = EndpointDB(user)
    db.sessions.append(make_session(user, token="session-token"))
    token = AuthToken(
        id=uuid.uuid4(),
        user_id=user.id,
        purpose=AuthTokenPurpose.EMAIL_VERIFICATION.value,
        token_hash=__import__("hashlib").sha256(b"verify-me").hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db.tokens.append(token)

    async with client_for(db) as client:
        client.cookies.set("memora_session", "session-token")
        response = await client.post(
            "/auth/verify-email",
            json={"token": "verify-me"},
        )

    assert response.status_code == 200
    assert token.used_at is not None
    assert db.commits == 1


def _verification_token(user: User, raw: str = "verify-me") -> AuthToken:
    return AuthToken(
        id=uuid.uuid4(),
        user_id=user.id,
        purpose=AuthTokenPurpose.EMAIL_VERIFICATION.value,
        token_hash=__import__("hashlib").sha256(raw.encode()).hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )


async def test_verifying_an_email_grants_the_configured_trial(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    db.tokens.append(_verification_token(user))
    monkeypatch.setattr(auth_endpoints.settings, "SIGNUP_GRANT_UNITS", 500)
    calls: list[tuple] = []

    async def fake_grant(db_arg, user_id, units, kind, ref, meta=None):
        calls.append((db_arg, user_id, units, kind, ref, meta))

    monkeypatch.setattr(auth_endpoints, "grant", fake_grant)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/verify-email",
            json={"token": "verify-me"},
        )

    assert response.status_code == 200
    assert calls == [
        (db, user.id, 500, "grant", f"signup:{user.id}", {"reason": "signup"})
    ]


async def test_an_already_verified_account_gets_no_second_trial(monkeypatch):
    user = make_user(email_verified_at=datetime.now(UTC))
    db = EndpointDB(user)
    db.tokens.append(_verification_token(user))
    monkeypatch.setattr(auth_endpoints.settings, "SIGNUP_GRANT_UNITS", 500)
    calls: list[tuple] = []

    async def fake_grant(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(auth_endpoints, "grant", fake_grant)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/verify-email",
            json={"token": "verify-me"},
        )

    assert response.status_code == 200
    assert calls == []


async def test_a_zero_trial_setting_grants_nothing(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    db.tokens.append(_verification_token(user))
    monkeypatch.setattr(auth_endpoints.settings, "SIGNUP_GRANT_UNITS", 0)
    calls: list[tuple] = []

    async def fake_grant(*args, **kwargs):
        calls.append(args)

    monkeypatch.setattr(auth_endpoints, "grant", fake_grant)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/verify-email",
            json={"token": "verify-me"},
        )

    assert response.status_code == 200
    assert calls == []


async def test_a_failed_trial_grant_does_not_undo_verification(monkeypatch, caplog):
    user = make_user()
    db = EndpointDB(user)
    db.tokens.append(_verification_token(user))
    monkeypatch.setattr(auth_endpoints.settings, "SIGNUP_GRANT_UNITS", 500)

    async def failing_grant(*args, **kwargs):
        raise RuntimeError("billing unavailable")

    monkeypatch.setattr(auth_endpoints, "grant", failing_grant)

    with caplog.at_level(logging.ERROR, logger=auth_endpoints.__name__):
        async with client_for(db) as client:
            response = await client.post(
                "/auth/verify-email",
                json={"token": "verify-me"},
            )

    assert response.status_code == 200
    assert response.json()["message"] == "Email verified"
    assert user.email_verified_at is not None
    assert db.rollbacks == 1
    record = next(r for r in caplog.records if r.levelno == logging.ERROR)
    message = record.getMessage()
    assert str(user.id) in message
    assert "500 signup credits" in message
    assert "POST /admin/credits/grant" in message
    assert "units=500" in message
    assert f"idempotency_key='signup:{user.id}'" in message
    assert "idempotent" in message
    assert record.exc_info is not None


async def test_verify_email_rejects_invalid_token():
    user = make_user()
    db = EndpointDB(user)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/verify-email",
            json={"token": "unknown-token"},
        )

    assert response.status_code == 400
    assert db.commits == 0


async def test_forgot_password_is_generic_for_unknown_accounts(email):
    user = make_user(email="known@example.com")
    db = EndpointDB(user)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/forgot-password",
            json={"email": "unknown@example.com"},
        )

    assert response.status_code == 202
    assert "reset link has been sent" in response.json()["message"]
    assert email.calls == []
    assert db.tokens == []


async def test_forgot_password_sends_a_reset_link_for_known_accounts(email):
    user = make_user(email="known@example.com")
    db = EndpointDB(user)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/forgot-password",
            json={"email": "known@example.com"},
        )

    assert response.status_code == 202
    assert len(db.tokens) == 1
    assert email.calls
    assert "reset-password?token=" in email.calls[0]["html"]


async def test_reset_password_updates_hash_and_revokes_sessions(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    session = make_session(user, token="session-token")
    db.sessions.append(session)
    token = AuthToken(
        id=uuid.uuid4(),
        user_id=user.id,
        purpose=AuthTokenPurpose.PASSWORD_RESET.value,
        token_hash=__import__("hashlib").sha256(b"reset-me").hexdigest(),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    db.tokens.append(token)
    monkeypatch.setattr(auth_endpoints, "hash_password", lambda _: "new-hash")

    async with client_for(db) as client:
        response = await client.post(
            "/auth/reset-password",
            json={
                "token": "reset-me",
                "new_password": "a-new-long-password",
                "confirm_password": "a-new-long-password",
            },
        )

    assert response.status_code == 200
    assert user.hashed_password == "new-hash"
    assert token.used_at is not None
    assert db.commits == 1


async def test_reset_password_rejects_invalid_token(monkeypatch):
    user = make_user()
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "hash_password", lambda _: "new-hash")

    async with client_for(db) as client:
        response = await client.post(
            "/auth/reset-password",
            json={
                "token": "expired-token",
                "new_password": "a-new-long-password",
                "confirm_password": "a-new-long-password",
            },
        )

    assert response.status_code == 400
    assert user.hashed_password != "new-hash"


def test_chat_session_model_still_has_owner_column():
    """Account deletion cascades from users; the owner column is the anchor."""
    assert "user_id" in ChatSession.__table__.columns


async def test_login_sets_a_secure_cookie_when_configured(monkeypatch):
    user = make_user(username="jdoe", email="jdoe@example.com")
    db = EndpointDB(user)
    monkeypatch.setattr(auth_endpoints, "verify_password", lambda *_: True)
    monkeypatch.setattr(auth_endpoints.settings, "COOKIE_SECURE", True)

    async with client_for(db) as client:
        response = await client.post(
            "/auth/login",
            json={"username_or_email": "jdoe", "password": "a-long-test-password"},
        )

    assert response.status_code == 200
    assert "secure" in response.headers["set-cookie"].lower()


def test_live_auth_token_index_is_partial_and_unique():
    index = next(
        index
        for index in AuthToken.__table__.indexes
        if index.name == "uq_auth_tokens_live"
    )

    assert index.unique is True
    assert index.dialect_options["postgresql"]["where"] is not None
