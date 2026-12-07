from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from api.v1.dependencies import get_current_session
from db import AuthToken, AuthTokenPurpose
from tests.support import FakeResult, make_session, make_user


class SessionDB:
    def __init__(self, rows):
        self.rows = rows
        self.commits = 0
        self.statements = []

    async def execute(self, statement):
        self.statements.append(statement)
        return FakeResult(self.rows)

    async def commit(self):
        self.commits += 1


def _row_for(user, session):
    now = datetime.now(UTC)
    if session.revoked_at is not None or session.expires_at <= now:
        return []
    return [(user, session)]


async def test_missing_session_cookie_is_401_without_bearer_challenge():
    db = SessionDB([])

    with pytest.raises(HTTPException) as raised:
        await get_current_session(session_cookie=None, db=db)

    assert raised.value.status_code == 401
    assert raised.value.headers is None


async def test_valid_session_returns_user_and_session():
    user = make_user()
    session = make_session(user, token="valid-cookie")
    db = SessionDB(_row_for(user, session))

    authenticated_user, authenticated_session = await get_current_session(
        session_cookie="valid-cookie",
        db=db,
    )

    assert authenticated_user is user
    assert authenticated_session is session
    assert db.commits == 0


@pytest.mark.parametrize(
    "session_kwargs",
    [
        {"expires_at": datetime.now(UTC) - timedelta(seconds=1)},
        {"revoked_at": datetime.now(UTC) - timedelta(minutes=1)},
    ],
    ids=["expired", "revoked"],
)
async def test_expired_or_revoked_session_is_rejected(session_kwargs):
    user = make_user()
    session = make_session(user, **session_kwargs)
    db = SessionDB(_row_for(user, session))

    with pytest.raises(HTTPException) as raised:
        await get_current_session(session_cookie="candidate", db=db)

    assert raised.value.status_code == 401
    assert raised.value.headers is None


async def test_session_close_to_expiry_slides_forward():
    user = make_user()
    now = datetime.now(UTC)
    session = make_session(
        user,
        expires_at=now + timedelta(hours=6),
        created_at=now - timedelta(days=2),
    )
    db = SessionDB([(user, session)])

    await get_current_session(session_cookie="candidate", db=db)

    assert db.commits == 1
    assert session.expires_at > now + timedelta(days=6)


async def test_sliding_refresh_never_exceeds_absolute_lifetime():
    user = make_user()
    now = datetime.now(UTC)
    session = make_session(
        user,
        expires_at=now + timedelta(hours=6),
        created_at=now - timedelta(days=29, hours=23),
    )
    db = SessionDB([(user, session)])

    await get_current_session(session_cookie="candidate", db=db)

    absolute_deadline = session.created_at + timedelta(days=30)
    assert db.commits == 1
    assert session.expires_at == absolute_deadline


async def test_expired_absolute_lifetime_is_not_extended():
    user = make_user()
    now = datetime.now(UTC)
    session = make_session(
        user,
        expires_at=now + timedelta(hours=6),
        created_at=now - timedelta(days=31),
    )
    db = SessionDB([(user, session)])

    await get_current_session(session_cookie="candidate", db=db)

    assert db.commits == 0


class TokenDB:
    """Minimal in-memory auth_tokens table for issue/consume behaviour."""

    def __init__(self):
        self.tokens: list[AuthToken] = []
        self.commits = 0
        self.flushes = 0
        self.events: list[str] = []

    def add(self, obj):
        self.events.append("add")
        if isinstance(obj, AuthToken):
            self.tokens.append(obj)

    async def flush(self):
        self.events.append("flush")
        self.flushes += 1

    async def commit(self):
        self.events.append("commit")
        self.commits += 1

    async def execute(self, statement):
        params = statement.compile().params
        hashes = [value for value in params.values() if isinstance(value, str) and len(value) == 64]
        purposes = [
            value
            for value in params.values()
            if value in {purpose.value for purpose in AuthTokenPurpose}
        ]
        purpose = purposes[0] if purposes else None
        now = datetime.now(UTC)

        if statement._for_update_arg is not None:
            digest = hashes[0] if hashes else None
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
            [token for token in self.tokens if token.purpose == purpose and token.used_at is None]
        )


async def test_issuing_a_token_stores_only_its_hash():
    from api.v1.dependencies import issue_auth_token

    db = TokenDB()
    raw = await issue_auth_token(
        db,
        "5a4c0a2f-1f1f-4f5c-9d5e-aaaaaaaaaaaa",
        AuthTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=24),
    )

    assert len(db.tokens) == 1
    assert db.tokens[0].token_hash != raw
    assert db.tokens[0].token_hash == hashlib.sha256(raw.encode("utf-8")).hexdigest()
    assert db.commits == 1
    # The UPDATE that expires old tokens must be flushed before the INSERT so
    # the partial unique index never sees two live rows.
    assert db.events.index("flush") < db.events.index("add")


async def test_issuing_again_invalidates_the_previous_live_token():
    from api.v1.dependencies import issue_auth_token

    db = TokenDB()
    kwargs = {
        "purpose": AuthTokenPurpose.PASSWORD_RESET,
        "ttl": timedelta(hours=1),
    }
    first = await issue_auth_token(db, "user-1", **kwargs)
    second = await issue_auth_token(db, "user-1", **kwargs)

    live = [token for token in db.tokens if token.used_at is None]
    assert len(live) == 1
    assert live[0].token_hash != first
    assert live[0].token_hash == hashlib.sha256(second.encode("utf-8")).hexdigest()


async def test_consuming_a_valid_token_marks_it_used_without_committing():
    from api.v1.dependencies import consume_auth_token, issue_auth_token

    db = TokenDB()
    raw = await issue_auth_token(
        db,
        "user-1",
        AuthTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=24),
    )
    commits_before = db.commits

    token = await consume_auth_token(db, raw, AuthTokenPurpose.EMAIL_VERIFICATION)

    assert token is not None
    assert token.used_at is not None
    assert db.commits == commits_before


async def test_consumed_token_cannot_be_reused():
    from api.v1.dependencies import consume_auth_token, issue_auth_token

    db = TokenDB()
    raw = await issue_auth_token(
        db,
        "user-1",
        AuthTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=24),
    )
    assert await consume_auth_token(db, raw, AuthTokenPurpose.EMAIL_VERIFICATION)

    assert await consume_auth_token(db, raw, AuthTokenPurpose.EMAIL_VERIFICATION) is None


async def test_expired_and_unknown_tokens_are_rejected():
    from api.v1.dependencies import consume_auth_token, issue_auth_token

    db = TokenDB()
    raw = await issue_auth_token(
        db,
        "user-1",
        AuthTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=24),
    )
    db.tokens[0].expires_at = datetime.now(UTC) - timedelta(seconds=1)

    assert await consume_auth_token(db, raw, AuthTokenPurpose.EMAIL_VERIFICATION) is None
    assert (
        await consume_auth_token(db, "not-a-real-token", AuthTokenPurpose.EMAIL_VERIFICATION)
        is None
    )


async def test_token_purpose_is_enforced():
    from api.v1.dependencies import consume_auth_token, issue_auth_token

    db = TokenDB()
    raw = await issue_auth_token(
        db,
        "user-1",
        AuthTokenPurpose.EMAIL_VERIFICATION,
        timedelta(hours=24),
    )

    assert await consume_auth_token(db, raw, AuthTokenPurpose.PASSWORD_RESET) is None
    assert await consume_auth_token(db, raw, AuthTokenPurpose.EMAIL_VERIFICATION) is not None
