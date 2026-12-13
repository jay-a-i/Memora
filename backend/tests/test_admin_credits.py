"""Admin credit grants: role enforcement, idempotency and validation."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from api.v1.dependencies import get_current_admin
from api.v1.endpoints import admin as admin_endpoints
from schemas import AdminCreditGrantRequest
from tests.support import FakeDB, make_user


def _admin():
    user = make_user(username="admin", email="admin@example.com")
    user.role = "admin"
    return user


def _request(user_id, *, units: int = 500, key: str = "support-1") -> AdminCreditGrantRequest:
    return AdminCreditGrantRequest(
        user_id=user_id,
        units=units,
        reason="goodwill",
        idempotency_key=key,
    )


async def test_a_non_admin_is_forbidden():
    with pytest.raises(HTTPException) as raised:
        await get_current_admin(make_user())

    assert raised.value.status_code == 403
    assert raised.value.detail == "Admin access required"


async def test_an_admin_passes_the_dependency():
    admin = _admin()

    assert await get_current_admin(admin) is admin


async def test_grant_returns_the_new_balance(monkeypatch):
    admin = _admin()
    target = make_user()
    db = FakeDB()
    db.get_result = target
    entry = SimpleNamespace(user_id=target.id, amount=500)
    grant = AsyncMockGrant(entry)
    monkeypatch.setattr(admin_endpoints, "grant", grant)

    async def fake_balance(_db, _user_id):
        return 15_000

    monkeypatch.setattr(admin_endpoints, "get_balance", fake_balance)

    response = await admin_endpoints.grant_credits(
        _request(target.id), admin=admin, db=db
    )

    assert response.user_id == target.id
    assert response.granted_units == 500
    assert response.balance_units == 15_000
    assert response.balance_credits == "1.5"
    assert grant.calls == [
        (
            target.id,
            500,
            "adjustment",
            "support-1",
            {"reason": "goodwill", "granted_by": str(admin.id)},
        )
    ]


async def test_a_retried_key_reports_the_original_grant(monkeypatch):
    admin = _admin()
    target = make_user()
    db = FakeDB()
    db.get_result = target
    # The service returns the first entry even when the retry asks for more.
    monkeypatch.setattr(
        admin_endpoints,
        "grant",
        AsyncMockGrant(SimpleNamespace(user_id=target.id, amount=500)),
    )

    async def fake_balance(_db, _user_id):
        return 5500

    monkeypatch.setattr(admin_endpoints, "get_balance", fake_balance)

    response = await admin_endpoints.grant_credits(
        _request(target.id, units=900), admin=admin, db=db
    )

    assert response.granted_units == 500
    assert response.balance_units == 5500


async def test_a_key_used_for_another_account_is_a_conflict(monkeypatch):
    admin = _admin()
    target = make_user()
    db = FakeDB()
    db.get_result = target
    monkeypatch.setattr(
        admin_endpoints,
        "grant",
        AsyncMockGrant(SimpleNamespace(user_id=uuid.uuid4(), amount=500)),
    )

    with pytest.raises(HTTPException) as raised:
        await admin_endpoints.grant_credits(_request(target.id), admin=admin, db=db)

    assert raised.value.status_code == 409


async def test_an_unknown_target_is_404(monkeypatch):
    admin = _admin()
    db = FakeDB()
    db.get_result = None
    called = AsyncMockGrant(None)
    monkeypatch.setattr(admin_endpoints, "grant", called)

    with pytest.raises(HTTPException) as raised:
        await admin_endpoints.grant_credits(
            _request(uuid.uuid4()), admin=admin, db=db
        )

    assert raised.value.status_code == 404
    assert called.calls == []


def test_units_must_be_positive():
    with pytest.raises(ValidationError):
        _request(uuid.uuid4(), units=0)
    with pytest.raises(ValidationError):
        _request(uuid.uuid4(), units=-5)


def test_reason_and_idempotency_key_are_required_and_trimmed():
    request = AdminCreditGrantRequest(
        user_id=uuid.uuid4(),
        units=5,
        reason="  goodwill  ",
        idempotency_key="  key-1  ",
    )
    assert (request.reason, request.idempotency_key) == ("goodwill", "key-1")

    with pytest.raises(ValidationError):
        AdminCreditGrantRequest(
            user_id=uuid.uuid4(), units=5, reason="   ", idempotency_key="key-1"
        )


class AsyncMockGrant:
    """Minimal async callable that records positional arguments."""

    def __init__(self, result) -> None:
        self.result = result
        self.calls: list[tuple] = []

    async def __call__(self, _db, user_id, units, kind, ref, meta):
        self.calls.append((user_id, units, kind, ref, meta))
        return self.result
