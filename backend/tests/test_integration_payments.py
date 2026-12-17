"""Real-PostgreSQL payment flows: fulfilment, refunds, webhooks and races.

Marked ``integration`` and skipped unless ``TEST_DATABASE_URL`` is set.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool
from starlette.requests import Request

import scripts.reconcile_payments as reconcile
from api.v1.endpoints import payments as payments_endpoints
from core import settings
from core.config import CreditPack
from db import CreditLedger, PaymentEvent, PaymentOrder, User
from schemas import CheckoutRequest, CheckoutVerifyRequest
from services.credits import get_balance, grant, settle_usage
from services.payments import fulfilment
from services.payments.razorpay import RazorpayProvider
from services.payments.types import (
    PaymentProviderError,
    ProviderOrder,
    ProviderPayment,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]

pytestmark = [
    pytest.mark.skipif(
        not os.environ.get("TEST_DATABASE_URL"),
        reason="TEST_DATABASE_URL not set; set it to run integration tests against a real Postgres/pgvector database",
    ),
    pytest.mark.integration,
]

WEBHOOK_SECRET = "whsec_test_integration"
KEY_SECRET = "key_secret_integration"


@pytest.fixture(scope="session")
def database_url() -> str:
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture(scope="session")
async def test_engine(database_url: str):
    engine = create_async_engine(database_url, echo=False, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def alembic_upgrade(database_url: str) -> AsyncGenerator[None, None]:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_DIR / "alembic.ini"))
    sync_url = make_url(database_url).set(drivername="postgresql+psycopg")
    config.set_main_option("sqlalchemy.url", sync_url.render_as_string(hide_password=False))

    await asyncio.to_thread(command.upgrade, config, "head")
    yield


@pytest.fixture(scope="session")
def session_factory(test_engine, alembic_upgrade) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_database(test_engine, alembic_upgrade) -> AsyncGenerator[None, None]:
    async with test_engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE payment_events, payment_orders, credit_ledger, "
                "credit_accounts, chat_messages, chat_sessions, document_chunks, "
                "documents, auth_tokens, user_sessions, users RESTART IDENTITY CASCADE"
            )
        )
    yield


@pytest.fixture
async def db_session(clean_database, session_factory) -> AsyncGenerator[AsyncSession, None]:
    async with session_factory() as session:
        yield session
        await session.rollback()


@pytest.fixture(autouse=True)
def payment_settings(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENTS_ENABLED", True)
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "razorpay")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_integration")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", KEY_SECRET)
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", WEBHOOK_SECRET)
    monkeypatch.setattr(
        settings,
        "CREDIT_PACKS",
        [
            CreditPack(
                id="starter",
                name="Starter pack",
                price_paise=50_000,
                credits=5,
            )
        ],
    )
    monkeypatch.setattr(settings, "CREDIT_UNITS_PER_CREDIT", 10_000)
    monkeypatch.setattr(settings, "MAX_OPEN_ORDERS_PER_USER", 5)


@pytest.fixture(autouse=True)
def allow_webhook_limit(monkeypatch):
    async def allow(_ip: str) -> None:
        return None

    monkeypatch.setattr(
        payments_endpoints, "check_payment_webhook_rate_limit", allow
    )


async def create_user_row(db: AsyncSession, suffix: str = "a") -> User:
    result = await db.execute(
        text(
            """
            INSERT INTO users (username, email, hashed_password, role, email_verified_at)
            VALUES (:username, :email, 'hashed', 'user', now())
            RETURNING id
            """
        ),
        {"username": f"user-{suffix}", "email": f"user-{suffix}@example.com"},
    )
    user_id = result.scalar_one()
    await db.commit()
    return (
        await db.execute(select(User).where(User.id == user_id))
    ).scalar_one()


class FakeProvider:
    provider_name = "razorpay"

    def __init__(self) -> None:
        self.create_calls: list[dict] = []
        self.create_error: Exception | None = None
        self.fetch_result: ProviderPayment | None = None
        self.fetch_error: Exception | None = None
        self.fetch_calls: list[str] = []

    async def create_order(self, *, amount_paise, currency, receipt, notes):
        self.create_calls.append(
            {
                "amount_paise": amount_paise,
                "currency": currency,
                "receipt": receipt,
                "notes": dict(notes),
            }
        )
        if self.create_error is not None:
            raise self.create_error
        return ProviderOrder(
            provider_order_id=f"order_{uuid.uuid4().hex[:12]}",
            amount_paise=amount_paise,
            currency=currency,
        )

    def verify_checkout_signature(self, *, provider_order_id, provider_payment_id, signature):
        return signature == "valid-signature"

    async def fetch_payment(self, provider_payment_id):
        self.fetch_calls.append(provider_payment_id)
        if self.fetch_error is not None:
            raise self.fetch_error
        assert self.fetch_result is not None
        return self.fetch_result

    async def fetch_order_payments(self, provider_order_id):
        return list(getattr(self, "order_payments", {}).get(provider_order_id, []))

    def parse_webhook(self, raw_body, headers):
        raise AssertionError("real provider used for webhook tests")


def _webhook_request(payload: dict, *, secret: str = WEBHOOK_SECRET) -> Request:
    body = json.dumps(payload).encode("utf-8")
    signature = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    event_id = str(payload.get("id", "evt"))
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode("ascii")),
        (b"x-razorpay-signature", signature.encode("ascii")),
        (b"x-razorpay-event-id", event_id.encode("ascii")),
    ]
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/v1/billing/webhooks/razorpay",
        "raw_path": b"/api/v1/billing/webhooks/razorpay",
        "query_string": b"",
        "root_path": "",
        "headers": headers,
        "client": ("127.0.0.1", 1234),
        "server": ("testserver", 443),
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def _captured_payload(
    event_id: str,
    provider_order_id: str,
    *,
    payment_id: str = "pay_test_1",
    amount: int = 50_000,
    currency: str = "INR",
) -> dict:
    return {
        "id": event_id,
        "event": "payment.captured",
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "order_id": provider_order_id,
                    "amount": amount,
                    "currency": currency,
                    "status": "captured",
                }
            }
        },
    }


def _refund_payload(
    event_id: str,
    *,
    refund_id: str,
    payment_id: str = "pay_test_1",
    amount: int,
    currency: str = "INR",
) -> dict:
    return {
        "id": event_id,
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": {
                    "id": refund_id,
                    "payment_id": payment_id,
                    "amount": amount,
                    "currency": currency,
                }
            }
        },
    }


def _failed_payload(
    event_id: str,
    provider_order_id: str,
    *,
    payment_id: str = "pay_failed_1",
) -> dict:
    return {
        "id": event_id,
        "event": "payment.failed",
        "payload": {
            "payment": {
                "entity": {
                    "id": payment_id,
                    "order_id": provider_order_id,
                    "amount": 50_000,
                    "currency": "INR",
                    "status": "failed",
                }
            }
        },
    }


def _dispute_payload(
    event_id: str,
    *,
    dispute_id: str = "disp_1",
    payment_id: str = "pay_test_1",
    amount: int = 50_000,
) -> dict:
    return {
        "id": event_id,
        "event": "payment.dispute.lost",
        "payload": {
            "dispute": {
                "entity": {
                    "id": dispute_id,
                    "payment_id": payment_id,
                    "amount": amount,
                    "currency": "INR",
                }
            }
        },
    }


async def _checkout(
    db: AsyncSession, user: User, provider: FakeProvider
) -> payments_endpoints.CheckoutResponse:
    return await payments_endpoints.create_checkout(
        payload=CheckoutRequest(pack_id="starter"),
        user=user,
        db=db,
        provider=provider,
    )


async def _verify_captured(
    db: AsyncSession,
    user: User,
    order_id: uuid.UUID,
    provider_order_id: str,
    *,
    payment_id: str = "pay_test_1",
):
    provider = FakeProvider()
    provider.fetch_result = ProviderPayment(
        provider_payment_id=payment_id,
        provider_order_id=provider_order_id,
        amount_paise=50_000,
        currency="INR",
        status="captured",
    )
    return await payments_endpoints.verify_checkout(
        payload=CheckoutVerifyRequest(
            order_id=order_id,
            provider_payment_id=payment_id,
            signature="valid-signature",
        ),
        user=user,
        db=db,
        provider=provider,
    )


def _real_provider() -> RazorpayProvider:
    return RazorpayProvider(
        "rzp_test_integration", KEY_SECRET, WEBHOOK_SECRET
    )


async def _ledger_rows(db: AsyncSession, user_id: uuid.UUID) -> list[CreditLedger]:
    result = await db.execute(
        select(CreditLedger)
        .where(CreditLedger.user_id == user_id)
        .order_by(CreditLedger.id)
    )
    return list(result.scalars().all())


# ---------------------------------------------------------------------------
# Checkout and verify
# ---------------------------------------------------------------------------


async def test_checkout_and_verify_captured_grants_once(db_session, session_factory):
    user = await create_user_row(db_session, "buyer")
    provider = FakeProvider()

    checkout = await _checkout(db_session, user, provider)
    assert checkout.amount_paise == 50_000
    assert checkout.currency == "INR"
    assert checkout.key_id == "rzp_test_integration"
    assert set(provider.create_calls[0]["notes"]) == {"order_id", "pack_id"}
    assert provider.create_calls[0]["notes"]["order_id"] == str(checkout.order_id)

    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.provider_order_id == checkout.provider_order_id
    assert order.credit_units == 50_000
    assert order.status == "created"

    response = await _verify_captured(
        db_session, user, checkout.order_id, checkout.provider_order_id
    )
    assert response.status == "paid"
    assert response.balance_units == 50_000
    assert response.balance_credits == "5"

    rows = await _ledger_rows(db_session, user.id)
    [entry] = rows
    assert entry.kind == "purchase"
    assert entry.amount == 50_000
    assert entry.ref == "pay_test_1"
    assert entry.meta_["reason"] == "Starter pack purchase"
    assert entry.meta_["order_id"] == str(checkout.order_id)

    fresh_order = (
        await db_session.execute(
            select(PaymentOrder)
            .where(PaymentOrder.id == checkout.order_id)
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    assert fresh_order.status == "paid"
    assert fresh_order.provider_payment_id == "pay_test_1"
    assert fresh_order.paid_at is not None

    # A repeated verify is idempotent: one row and one balance increase.
    again = await _verify_captured(
        db_session, user, checkout.order_id, checkout.provider_order_id
    )
    assert again.status == "paid"
    assert again.balance_units == 50_000
    assert len(await _ledger_rows(db_session, user.id)) == 1


async def test_checkout_provider_failure_marks_order_failed_in_db(db_session):
    user = await create_user_row(db_session, "failcheckout")
    provider = FakeProvider()
    provider.create_error = PaymentProviderError("provider body secret")

    with pytest.raises(HTTPException) as raised:
        await _checkout(db_session, user, provider)
    assert raised.value.status_code == 502
    assert "provider body secret" not in str(raised.value.detail)

    orders = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.user_id == user.id)
        )
    ).scalars().all()
    assert len(orders) == 1
    assert orders[0].status == "failed"


async def test_checkout_open_order_limit_is_enforced_in_db(db_session, monkeypatch):
    monkeypatch.setattr(settings, "MAX_OPEN_ORDERS_PER_USER", 1)
    user = await create_user_row(db_session, "limit")
    provider = FakeProvider()

    await _checkout(db_session, user, provider)
    with pytest.raises(HTTPException) as raised:
        await _checkout(db_session, user, provider)

    assert raised.value.status_code == 429
    assert len(provider.create_calls) == 1


async def test_verify_authorized_grants_nothing_and_webhook_finishes_it(db_session):
    user = await create_user_row(db_session, "authorized")
    provider = FakeProvider()
    checkout = await _checkout(db_session, user, provider)

    verify_provider = FakeProvider()
    verify_provider.fetch_result = ProviderPayment(
        provider_payment_id="pay_auth_1",
        provider_order_id=checkout.provider_order_id,
        amount_paise=50_000,
        currency="INR",
        status="authorized",
    )
    response = await payments_endpoints.verify_checkout(
        payload=CheckoutVerifyRequest(
            order_id=checkout.order_id,
            provider_payment_id="pay_auth_1",
            signature="valid-signature",
        ),
        user=user,
        db=db_session,
        provider=verify_provider,
    )
    assert response.status == "pending"
    assert response.balance_units is None
    assert await _ledger_rows(db_session, user.id) == []

    ack = await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _captured_payload(
                "evt_authorized_capture",
                checkout.provider_order_id,
                payment_id="pay_auth_1",
            )
        ),
        db=db_session,
        provider=_real_provider(),
    )
    assert ack.status == "ok"
    assert await get_balance(db_session, user.id) == 50_000
    assert len(await _ledger_rows(db_session, user.id)) == 1


async def test_verify_rejects_another_users_order_without_fetching(db_session):
    owner = await create_user_row(db_session, "owner")
    other = await create_user_row(db_session, "other")
    checkout = await _checkout(db_session, owner, FakeProvider())
    provider = FakeProvider()
    provider.fetch_result = ProviderPayment(
        provider_payment_id="pay_x",
        provider_order_id=checkout.provider_order_id,
        amount_paise=50_000,
        currency="INR",
        status="captured",
    )

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=checkout.order_id,
                provider_payment_id="pay_x",
                signature="valid-signature",
            ),
            user=other,
            db=db_session,
            provider=provider,
        )
    assert raised.value.status_code == 404
    assert provider.fetch_calls == []


# ---------------------------------------------------------------------------
# Webhook: signature, dedupe, unknown, failed then success
# ---------------------------------------------------------------------------


async def test_webhook_bad_signature_does_no_database_work(db_session):
    provider = _real_provider()
    request = _webhook_request(
        _captured_payload("evt_bad_sig", "order_unknown"),
        secret="wrong-secret",
    )
    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.razorpay_webhook(
            request=request, db=db_session, provider=provider
        )
    assert raised.value.status_code == 400
    events = (await db_session.execute(select(PaymentEvent))).scalars().all()
    assert events == []


async def test_webhook_duplicate_delivery_is_processed_once(db_session):
    user = await create_user_row(db_session, "dupe")
    checkout = await _checkout(db_session, user, FakeProvider())
    provider = _real_provider()
    payload = _captured_payload("evt_dupe", checkout.provider_order_id)

    first = await payments_endpoints.razorpay_webhook(
        request=_webhook_request(payload), db=db_session, provider=provider
    )
    second = await payments_endpoints.razorpay_webhook(
        request=_webhook_request(payload), db=db_session, provider=provider
    )

    assert first.status == second.status == "ok"
    rows = await _ledger_rows(db_session, user.id)
    assert len(rows) == 1
    assert await get_balance(db_session, user.id) == 50_000
    events = (await db_session.execute(select(PaymentEvent))).scalars().all()
    assert len(events) == 1
    assert events[0].processed_at is not None
    assert events[0].event_type == "payment_captured"


async def test_webhook_unknown_order_is_acknowledged_with_warning(db_session, caplog):
    provider = _real_provider()
    payload = _captured_payload("evt_unknown_order", "order_not_local")
    body = json.dumps(payload).encode()
    with caplog.at_level(logging.WARNING, logger="services.payments.fulfilment"):
        response = await payments_endpoints.razorpay_webhook(
            request=_webhook_request(payload), db=db_session, provider=provider
        )

    assert response.status == "ok"
    assert any("unknown order" in record.getMessage() for record in caplog.records)
    assert all(body.decode() not in record.getMessage() for record in caplog.records)
    event = (await db_session.execute(select(PaymentEvent))).scalar_one()
    assert event.processed_at is not None


async def test_webhook_failed_payment_marks_failed_and_later_capture_fulfils(db_session):
    user = await create_user_row(db_session, "failed")
    user_id = user.id
    checkout = await _checkout(db_session, user, FakeProvider())
    provider = _real_provider()

    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _failed_payload("evt_failed_1", checkout.provider_order_id)
        ),
        db=db_session,
        provider=provider,
    )
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.status == "failed"
    assert order.provider_payment_id is None
    assert await _ledger_rows(db_session, user_id) == []

    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _captured_payload(
                "evt_capture_after_fail",
                checkout.provider_order_id,
                payment_id="pay_late_success",
            )
        ),
        db=db_session,
        provider=provider,
    )
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.status == "paid"
    assert order.provider_payment_id == "pay_late_success"
    assert await get_balance(db_session, user_id) == 50_000


async def test_webhook_refused_amount_mismatch_acknowledges_and_grants_nothing(
    db_session, caplog
):
    user = await create_user_row(db_session, "mismatch")
    checkout = await _checkout(db_session, user, FakeProvider())
    payload = _captured_payload(
        "evt_mismatch",
        checkout.provider_order_id,
        amount=49_999,
    )

    with caplog.at_level(logging.WARNING, logger="services.payments.fulfilment"):
        response = await payments_endpoints.razorpay_webhook(
            request=_webhook_request(payload),
            db=db_session,
            provider=_real_provider(),
        )

    assert response.status == "ok"
    assert any("refused" in record.getMessage() for record in caplog.records)
    assert await _ledger_rows(db_session, user.id) == []
    assert await get_balance(db_session, user.id) == 0


# ---------------------------------------------------------------------------
# Refunds, disputes, shortfalls
# ---------------------------------------------------------------------------


async def test_partial_and_full_refunds_reverse_proportionally_never_more_than_units(
    db_session,
):
    user = await create_user_row(db_session, "refunds")
    user_id = user.id
    checkout = await _checkout(db_session, user, FakeProvider())
    await _verify_captured(
        db_session, user, checkout.order_id, checkout.provider_order_id
    )
    provider = _real_provider()

    # 16667 paise is one third (floored) of the 50000 paise order.
    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _refund_payload(
                "evt_refund_1",
                refund_id="rfnd_1",
                amount=16_667,
            )
        ),
        db=db_session,
        provider=provider,
    )
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.status == "partially_refunded"
    assert order.refunded_paise == 16_667
    rows = await _ledger_rows(db_session, user_id)
    reversal = [row for row in rows if row.kind == "reversal"]
    assert len(reversal) == 1
    assert reversal[0].ref == "rfnd_1"
    assert reversal[0].amount == -16_667
    assert reversal[0].meta_["reason"] == "Refund adjustment"
    assert await get_balance(db_session, user_id) == 33_333

    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _refund_payload(
                "evt_refund_2",
                refund_id="rfnd_2",
                amount=16_667,
            )
        ),
        db=db_session,
        provider=provider,
    )
    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _refund_payload(
                "evt_refund_3",
                refund_id="rfnd_3",
                amount=16_666,
            )
        ),
        db=db_session,
        provider=provider,
    )
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.status == "refunded"
    assert order.refunded_paise == 50_000
    rows = await _ledger_rows(db_session, user_id)
    reversals = [row for row in rows if row.kind == "reversal"]
    assert [row.ref for row in reversals] == ["rfnd_1", "rfnd_2", "rfnd_3"]
    total_reversed = -sum(row.amount for row in reversals)
    assert total_reversed == 50_000
    assert total_reversed <= order.credit_units
    assert await get_balance(db_session, user_id) == 0

    # A duplicate refund event (new event id, same refund id) is idempotent.
    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _refund_payload(
                "evt_refund_3_again",
                refund_id="rfnd_3",
                amount=16_666,
            )
        ),
        db=db_session,
        provider=provider,
    )
    rows = await _ledger_rows(db_session, user_id)
    assert len([row for row in rows if row.kind == "reversal"]) == 3
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.refunded_paise == 50_000


async def test_refund_shortfall_is_recorded_on_entry_and_order_and_logged(
    db_session, caplog
):
    user = await create_user_row(db_session, "shortfall")
    checkout = await _checkout(db_session, user, FakeProvider())
    await _verify_captured(
        db_session, user, checkout.order_id, checkout.provider_order_id
    )
    charged = await settle_usage(db_session, user.id, 40_000, "usage-ref-1")
    assert charged == 40_000
    assert await get_balance(db_session, user.id) == 10_000

    with caplog.at_level(logging.WARNING, logger="services.credits"):
        await payments_endpoints.razorpay_webhook(
            request=_webhook_request(
                _refund_payload(
                    "evt_full_refund_short",
                    refund_id="rfnd_short",
                    amount=50_000,
                )
            ),
            db=db_session,
            provider=_real_provider(),
        )

    assert any("short by" in record.getMessage() for record in caplog.records)
    rows = await _ledger_rows(db_session, user.id)
    reversal = [row for row in rows if row.kind == "reversal"][0]
    assert reversal.amount == -10_000
    assert reversal.meta_["shortfall_units"] == 40_000
    assert await get_balance(db_session, user.id) == 0
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.status == "refunded"
    assert order.refunded_paise == 50_000
    assert order.reversal_shortfall_units == 40_000


async def test_lost_dispute_is_treated_as_a_full_refund(db_session):
    user = await create_user_row(db_session, "dispute")
    user_id = user.id
    checkout = await _checkout(db_session, user, FakeProvider())
    await _verify_captured(
        db_session, user, checkout.order_id, checkout.provider_order_id
    )
    await settle_usage(db_session, user.id, 5_000, "usage-dispute")

    await payments_endpoints.razorpay_webhook(
        request=_webhook_request(
            _dispute_payload("evt_dispute_lost", dispute_id="disp_9")
        ),
        db=db_session,
        provider=_real_provider(),
    )

    rows = await _ledger_rows(db_session, user_id)
    reversal = [row for row in rows if row.kind == "reversal"][0]
    assert reversal.ref == "disp_9"
    assert reversal.amount == -45_000
    assert reversal.meta_["reason"] == "Chargeback adjustment"
    assert reversal.meta_["shortfall_units"] == 5_000
    db_session.expire_all()
    order = (
        await db_session.execute(
            select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
        )
    ).scalar_one()
    assert order.status == "refunded"
    assert order.refunded_paise == 50_000
    assert order.reversal_shortfall_units == 5_000
    assert await get_balance(db_session, user_id) == 0


# ---------------------------------------------------------------------------
# Crash recovery and concurrency (real Postgres)
# ---------------------------------------------------------------------------


async def test_crash_between_grant_and_order_update_is_recovered(
    db_session, session_factory, monkeypatch
):
    user = await create_user_row(db_session, "crash")
    checkout = await _checkout(db_session, user, FakeProvider())

    async def crash(*args, **kwargs):
        raise RuntimeError("simulated crash after grant")

    monkeypatch.setattr(fulfilment, "_record_paid", crash)
    with pytest.raises(RuntimeError, match="simulated crash"):
        await fulfilment.fulfil_order(
            db_session,
            checkout.order_id,
            "pay_crash_1",
            50_000,
            "INR",
        )

    # The grant committed, but the order is still created.
    async with session_factory() as check_db:
        order = (
            await check_db.execute(
                select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
            )
        ).scalar_one()
        assert order.status == "created"
        assert order.provider_payment_id is None
        rows = await _ledger_rows(check_db, user.id)
        assert len(rows) == 1
        assert rows[0].kind == "purchase"
        assert rows[0].ref == "pay_crash_1"
        assert await get_balance(check_db, user.id) == 50_000

    monkeypatch.undo()
    async with session_factory() as retry_db:
        entry = await fulfilment.fulfil_order(
            retry_db,
            checkout.order_id,
            "pay_crash_1",
            50_000,
            "INR",
        )
        assert entry.ref == "pay_crash_1"

    async with session_factory() as check_db:
        order = (
            await check_db.execute(
                select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
            )
        ).scalar_one()
        assert order.status == "paid"
        assert order.provider_payment_id == "pay_crash_1"
        assert order.paid_at is not None
        rows = await _ledger_rows(check_db, user.id)
        assert len(rows) == 1
        assert await get_balance(check_db, user.id) == 50_000


async def test_concurrent_verify_and_webhook_race_grants_exactly_once(
    db_session, session_factory
):
    user = await create_user_row(db_session, "race")
    checkout = await _checkout(db_session, user, FakeProvider())

    verify_provider = FakeProvider()
    verify_provider.fetch_result = ProviderPayment(
        provider_payment_id="pay_race_1",
        provider_order_id=checkout.provider_order_id,
        amount_paise=50_000,
        currency="INR",
        status="captured",
    )
    webhook_provider = _real_provider()
    webhook_request = _webhook_request(
        _captured_payload(
            "evt_race_1",
            checkout.provider_order_id,
            payment_id="pay_race_1",
        )
    )

    async with session_factory() as verify_db, session_factory() as webhook_db:
        verify_task = payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=checkout.order_id,
                provider_payment_id="pay_race_1",
                signature="valid-signature",
            ),
            user=user,
            db=verify_db,
            provider=verify_provider,
        )
        webhook_task = payments_endpoints.razorpay_webhook(
            request=webhook_request,
            db=webhook_db,
            provider=webhook_provider,
        )
        verify_result, webhook_result = await asyncio.gather(
            verify_task, webhook_task
        )

    assert verify_result.status == "paid"
    assert webhook_result.status == "ok"

    async with session_factory() as check_db:
        rows = await _ledger_rows(check_db, user.id)
        purchases = [row for row in rows if row.kind == "purchase"]
        assert len(purchases) == 1
        assert purchases[0].ref == "pay_race_1"
        assert await get_balance(check_db, user.id) == 50_000
        order = (
            await check_db.execute(
                select(PaymentOrder).where(PaymentOrder.id == checkout.order_id)
            )
        ).scalar_one()
        assert order.status == "paid"
        assert order.provider_payment_id == "pay_race_1"


# ---------------------------------------------------------------------------
# Reconciliation script (item 4)
# ---------------------------------------------------------------------------


async def test_reconcile_payments_fulfils_only_aged_open_captured_orders_and_is_safe_to_repeat(
    db_session,
):
    user = await create_user_row(db_session, "reconcile")
    user_id = user.id
    setup_provider = FakeProvider()

    old_captured = await _checkout(db_session, user, setup_provider)
    fresh_captured = await _checkout(db_session, user, setup_provider)
    old_placeholder = await _checkout(db_session, user, setup_provider)
    ancient_captured = await _checkout(db_session, user, setup_provider)
    old_unpaid = await _checkout(db_session, user, setup_provider)

    now = datetime.now(UTC)
    old_time = now - timedelta(minutes=20)
    fresh_time = now - timedelta(minutes=2)
    ancient_time = now - timedelta(days=8)
    updates = [
        (old_captured.order_id, old_time, None),
        (fresh_captured.order_id, fresh_time, None),
        (
            old_placeholder.order_id,
            old_time,
            f"{fulfilment.PENDING_PROVIDER_ORDER_PREFIX}{uuid.uuid4()}",
        ),
        (ancient_captured.order_id, ancient_time, None),
        (old_unpaid.order_id, old_time, None),
    ]
    for order_id, created_at, provider_order_id in updates:
        values = {"created_at": created_at, "updated_at": created_at}
        if provider_order_id is not None:
            values["provider_order_id"] = provider_order_id
        await db_session.execute(
            update(PaymentOrder)
            .where(PaymentOrder.id == order_id)
            .values(**values)
        )
    await db_session.commit()
    db_session.expire_all()

    def _captured(order_id: uuid.UUID, provider_order_id: str, payment_id: str):
        return ProviderPayment(
            provider_payment_id=payment_id,
            provider_order_id=provider_order_id,
            amount_paise=50_000,
            currency="INR",
            status="captured",
        )

    provider = FakeProvider()
    provider.order_payments = {
        old_captured.provider_order_id: [
            _captured(
                old_captured.order_id,
                old_captured.provider_order_id,
                "pay_reconcile_old",
            )
        ],
        fresh_captured.provider_order_id: [
            _captured(
                fresh_captured.order_id,
                fresh_captured.provider_order_id,
                "pay_reconcile_fresh",
            )
        ],
        ancient_captured.provider_order_id: [
            _captured(
                ancient_captured.order_id,
                ancient_captured.provider_order_id,
                "pay_reconcile_ancient",
            )
        ],
    }

    first = await reconcile.reconcile_open_orders(
        db_session, provider, min_age_minutes=10
    )
    assert first == {
        "scanned": 3,
        "fulfilled": 1,
        "no_payment": 1,
        "refused": 0,
        "skipped_placeholder": 1,
        "skipped_provider": 0,
        "errors": 0,
    }

    db_session.expire_all()

    async def status(order_id: uuid.UUID) -> str:
        row = (
            await db_session.execute(
                select(PaymentOrder).where(PaymentOrder.id == order_id)
            )
        ).scalar_one()
        value = row.status
        db_session.expire_all()
        return value

    assert await status(old_captured.order_id) == "paid"
    assert await status(fresh_captured.order_id) == "created"
    assert await status(old_placeholder.order_id) == "created"
    assert await status(ancient_captured.order_id) == "created"
    assert await status(old_unpaid.order_id) == "created"
    assert await get_balance(db_session, user_id) == 50_000
    rows = await _ledger_rows(db_session, user_id)
    assert [row.kind for row in rows] == ["purchase"]
    assert rows[0].ref == "pay_reconcile_old"

    # Safe to repeat: the fulfilled order is no longer open, and nothing is
    # granted twice.
    second = await reconcile.reconcile_open_orders(
        db_session, provider, min_age_minutes=10
    )
    assert second["scanned"] == 2
    assert second["fulfilled"] == 0
    assert second["no_payment"] == 1
    assert second["skipped_placeholder"] == 1
    assert await get_balance(db_session, user_id) == 50_000
    assert len(await _ledger_rows(db_session, user_id)) == 1
    assert await status(fresh_captured.order_id) == "created"
    assert await status(ancient_captured.order_id) == "created"
