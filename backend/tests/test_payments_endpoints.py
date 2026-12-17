"""Unit tests for payment endpoints and fulfilment helpers without a database."""

from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.sql.dml import Update
from starlette.requests import Request

from api.v1.dependencies import enforce_billing_checkout_rate_limit
from api.v1.endpoints import billing as billing_endpoints
from api.v1.endpoints import payments as payments_endpoints
from core import settings
from core.config import CreditPack
from db import CreditLedger, PaymentEvent, PaymentOrder
from schemas import CheckoutRequest, CheckoutVerifyRequest
from services.payments.types import (
    PaymentProviderError,
    ProviderOrder,
    ProviderPayment,
    WebhookEvent,
)
from tests.support import FakeDB, FakeResult, make_user


def _pack(**overrides) -> CreditPack:
    data = {
        "id": "starter",
        "name": "Starter pack",
        "price_paise": 50_000,
        "credits": 5,
    }
    data.update(overrides)
    return CreditPack(**data)


@pytest.fixture(autouse=True)
def payment_settings(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENTS_ENABLED", True)
    monkeypatch.setattr(settings, "PAYMENT_PROVIDER", "razorpay")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_key_id")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "test-secret")
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", "test-webhook-secret")
    monkeypatch.setattr(settings, "CREDIT_PACKS", [_pack()])
    monkeypatch.setattr(settings, "CREDIT_UNITS_PER_CREDIT", 10_000)
    monkeypatch.setattr(settings, "MAX_OPEN_ORDERS_PER_USER", 5)


@pytest.fixture(autouse=True)
def allow_webhook_limit(monkeypatch):
    async def allow(_ip: str) -> None:
        return None

    monkeypatch.setattr(
        "api.v1.endpoints.payments.check_payment_webhook_rate_limit", allow
    )


class FakeProvider:
    provider_name = "razorpay"

    def __init__(self) -> None:
        self.create_calls: list[dict] = []
        self.create_error: Exception | None = None
        self.provider_order: ProviderOrder | None = None
        self.verify_result = True
        self.signature_calls: list[dict] = []
        self.fetch_result: ProviderPayment | None = None
        self.fetch_error: Exception | None = None
        self.fetch_calls: list[str] = []

    async def create_order(self, *, amount_paise, currency, receipt, notes):
        self.create_calls.append(
            {
                "amount_paise": amount_paise,
                "currency": currency,
                "receipt": receipt,
                "notes": notes,
            }
        )
        if self.create_error is not None:
            raise self.create_error
        if self.provider_order is not None:
            return self.provider_order
        return ProviderOrder(
            provider_order_id="order_test_1",
            amount_paise=amount_paise,
            currency=currency,
        )

    def verify_checkout_signature(self, *, provider_order_id, provider_payment_id, signature):
        self.signature_calls.append(
            {
                "provider_order_id": provider_order_id,
                "provider_payment_id": provider_payment_id,
                "signature": signature,
            }
        )
        return self.verify_result

    async def fetch_payment(self, provider_payment_id):
        self.fetch_calls.append(provider_payment_id)
        if self.fetch_error is not None:
            raise self.fetch_error
        if self.fetch_result is None:
            raise AssertionError("fetch_result not configured")
        return self.fetch_result

    async def fetch_order_payments(self, provider_order_id):
        return []

    def parse_webhook(self, raw_body, headers):
        raise AssertionError("parse_webhook not configured for this test")


class PaymentDB(FakeDB):
    def __init__(self, *, open_orders: int = 0, order: PaymentOrder | None = None) -> None:
        super().__init__(self._route)
        self.open_orders = open_orders
        self.order = order
        self.queries: list[str] = []

    def _route(self, statement) -> FakeResult:
        sql = str(statement).lower()
        self.queries.append(sql)
        if "payment_orders" in sql and "count" in sql:
            return FakeResult([self.open_orders])
        if "payment_orders" in sql:
            return FakeResult([self.order] if self.order is not None else [])
        return FakeResult([])


def _order(user_id: uuid.UUID, **overrides) -> PaymentOrder:
    data = {
        "id": uuid.uuid4(),
        "user_id": user_id,
        "provider": "razorpay",
        "provider_order_id": "order_test_1",
        "pack_id": "starter",
        "amount_paise": 50_000,
        "currency": "INR",
        "credit_units": 50_000,
        "status": "created",
        "meta_": {"pack_name": "Starter pack"},
    }
    data.update(overrides)
    order = PaymentOrder(**data)
    # Python-side timestamps are normally populated on flush; set them here
    # for direct endpoint tests with the fake session.
    order.created_at = datetime.now(UTC)
    order.updated_at = order.created_at
    return order


# ---------------------------------------------------------------------------
# Packs
# ---------------------------------------------------------------------------


async def test_packs_are_empty_when_payments_are_disabled(monkeypatch):
    from fastapi import Response

    monkeypatch.setattr(settings, "PAYMENTS_ENABLED", False)
    response = Response()

    payload = await payments_endpoints.get_credit_packs(response=response)

    assert payload.enabled is False
    assert payload.currency == "INR"
    assert payload.packs == []
    assert "max-age=" in response.headers["cache-control"]


async def test_packs_are_formatted_without_floats():
    from fastapi import Response

    monkeypatch_packs = [
        _pack(id="starter", name="Starter pack", price_paise=50_000, credits=5),
        _pack(id="plus", name="Plus", price_paise=123_45, credits=12),
    ]
    original = settings.CREDIT_PACKS
    try:
        settings.CREDIT_PACKS = monkeypatch_packs
        response = Response()
        payload = await payments_endpoints.get_credit_packs(response=response)
    finally:
        settings.CREDIT_PACKS = original

    assert payload.enabled is True
    assert payload.currency == "INR"
    assert [pack.model_dump() for pack in payload.packs] == [
        {
            "id": "starter",
            "name": "Starter pack",
            "price_paise": 50_000,
            "price_display": "₹500",
            "credits": 5,
        },
        {
            "id": "plus",
            "name": "Plus",
            "price_paise": 12_345,
            "price_display": "₹123.45",
            "credits": 12,
        },
    ]


# ---------------------------------------------------------------------------
# Checkout
# ---------------------------------------------------------------------------


async def test_checkout_uses_server_pack_values_and_only_safe_notes():
    user = make_user(email="buyer@example.com")
    db = PaymentDB()
    provider = FakeProvider()

    response = await payments_endpoints.create_checkout(
        payload=CheckoutRequest(pack_id="starter"),
        user=user,
        db=db,
        provider=provider,
    )

    assert response.provider == "razorpay"
    assert response.provider_order_id == "order_test_1"
    assert response.key_id == "rzp_test_key_id"
    assert response.amount_paise == 50_000
    assert response.currency == "INR"
    assert response.pack_name == "Starter pack"
    assert response.prefill_email == "buyer@example.com"
    assert response.order_id == db.added[0].id

    [call] = provider.create_calls
    assert call["amount_paise"] == 50_000
    assert call["currency"] == "INR"
    assert len(call["receipt"]) <= 40
    assert set(call["notes"]) == {"order_id", "pack_id"}
    assert call["notes"] == {"order_id": str(response.order_id), "pack_id": "starter"}

    [order] = db.added
    assert order.user_id == user.id
    assert order.credit_units == 50_000
    assert order.amount_paise == 50_000
    assert order.provider_order_id == "order_test_1"
    assert order.status == "created"
    assert order.meta_ == {"pack_name": "Starter pack"}


async def test_checkout_rejects_an_unknown_pack_before_touching_the_provider():
    user = make_user()
    db = PaymentDB()
    provider = FakeProvider()

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.create_checkout(
            payload=CheckoutRequest(pack_id="missing"),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 404
    assert provider.create_calls == []
    assert db.added == []


async def test_checkout_enforces_open_order_limit(monkeypatch):
    monkeypatch.setattr(settings, "MAX_OPEN_ORDERS_PER_USER", 2)
    user = make_user()
    db = PaymentDB(open_orders=2)
    provider = FakeProvider()

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.create_checkout(
            payload=CheckoutRequest(pack_id="starter"),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 429
    assert provider.create_calls == []
    assert db.added == []
    # The rolling-hour window is part of the count query.
    count_query = db.queries[0]
    assert "payment_orders" in count_query and "count" in count_query


async def test_checkout_marks_local_order_failed_on_provider_error_without_leaking_body():
    user = make_user()
    db = PaymentDB()
    provider = FakeProvider()
    provider.create_error = PaymentProviderError("provider raw body: internal ids")

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.create_checkout(
            payload=CheckoutRequest(pack_id="starter"),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 502
    assert "provider raw body" not in str(raised.value.detail)
    assert "internal ids" not in str(raised.value.detail)
    [order] = db.added
    assert order.status == "failed"


async def test_checkout_rejects_a_provider_order_whose_amount_differs():
    user = make_user()
    db = PaymentDB()
    provider = FakeProvider()
    provider.provider_order = ProviderOrder(
        provider_order_id="order_bad",
        amount_paise=100,
        currency="INR",
    )

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.create_checkout(
            payload=CheckoutRequest(pack_id="starter"),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 502
    assert db.added[0].status == "failed"


# ---------------------------------------------------------------------------
# Verify
# ---------------------------------------------------------------------------


def _payment(order: PaymentOrder, **overrides) -> ProviderPayment:
    data = {
        "provider_payment_id": "pay_test_1",
        "provider_order_id": order.provider_order_id,
        "amount_paise": order.amount_paise,
        "currency": order.currency,
        "status": "captured",
    }
    data.update(overrides)
    return ProviderPayment(**data)


async def test_verify_rejects_another_users_order_with_404():
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=None)
    provider = FakeProvider()

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=order.id,
                provider_payment_id="pay_test_1",
                signature="sig",
            ),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 404
    assert provider.signature_calls == []
    assert provider.fetch_calls == []


async def test_verify_rejects_an_order_from_another_provider():
    user = make_user()
    order = _order(user.id, provider="other")
    db = PaymentDB(order=order)
    provider = FakeProvider()

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=order.id,
                provider_payment_id="pay_test_1",
                signature="sig",
            ),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 404
    assert provider.signature_calls == []


async def test_verify_rejects_a_bad_signature_without_fetching():
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=order)
    provider = FakeProvider()
    provider.verify_result = False

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=order.id,
                provider_payment_id="pay_test_1",
                signature="bad",
            ),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 400
    assert provider.fetch_calls == []
    assert provider.signature_calls[0]["provider_payment_id"] == "pay_test_1"


async def test_verify_authorized_payment_returns_pending_without_granting(monkeypatch):
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=order)
    provider = FakeProvider()
    provider.fetch_result = _payment(order, status="authorized")
    fulfil = AsyncMock()
    monkeypatch.setattr(payments_endpoints, "fulfil_order", fulfil)

    response = await payments_endpoints.verify_checkout(
        payload=CheckoutVerifyRequest(
            order_id=order.id,
            provider_payment_id="pay_test_1",
            signature="sig",
        ),
        user=user,
        db=db,
        provider=provider,
    )

    assert response.status == "pending"
    assert response.balance_units is None
    assert response.balance_credits is None
    assert fulfil.await_count == 0


async def test_verify_captured_payment_fulfils_and_returns_new_balance(monkeypatch):
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=order)
    db.balance = 75_000
    provider = FakeProvider()
    provider.fetch_result = _payment(order)
    fulfil = AsyncMock()
    monkeypatch.setattr(payments_endpoints, "fulfil_order", fulfil)

    response = await payments_endpoints.verify_checkout(
        payload=CheckoutVerifyRequest(
            order_id=order.id,
            provider_payment_id="pay_test_1",
            signature="sig",
        ),
        user=user,
        db=db,
        provider=provider,
    )

    assert response.status == "paid"
    assert response.balance_units == 75_000
    assert response.balance_credits == "7.5"
    fulfil.assert_awaited_once_with(
        db, order.id, "pay_test_1", 50_000, "INR"
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider_order_id": "order_other"},
        {"amount_paise": 49_999},
        {"currency": "USD"},
    ],
)
async def test_verify_rejects_payment_details_that_do_not_match_the_order(
    monkeypatch, overrides
):
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=order)
    provider = FakeProvider()
    provider.fetch_result = _payment(order, **overrides)
    fulfil = AsyncMock()
    monkeypatch.setattr(payments_endpoints, "fulfil_order", fulfil)

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=order.id,
                provider_payment_id="pay_test_1",
                signature="sig",
            ),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 400
    assert fulfil.await_count == 0


async def test_verify_rejects_a_failed_payment_without_granting(monkeypatch):
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=order)
    provider = FakeProvider()
    provider.fetch_result = _payment(order, status="failed")
    fulfil = AsyncMock()
    monkeypatch.setattr(payments_endpoints, "fulfil_order", fulfil)

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=order.id,
                provider_payment_id="pay_test_1",
                signature="sig",
            ),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 400
    assert fulfil.await_count == 0


async def test_verify_provider_error_is_502_without_leaking_text():
    user = make_user()
    order = _order(user.id)
    db = PaymentDB(order=order)
    provider = FakeProvider()
    provider.fetch_error = PaymentProviderError("raw provider internal response")

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.verify_checkout(
            payload=CheckoutVerifyRequest(
                order_id=order.id,
                provider_payment_id="pay_test_1",
                signature="sig",
            ),
            user=user,
            db=db,
            provider=provider,
        )

    assert raised.value.status_code == 502
    assert "raw provider" not in str(raised.value.detail)


# ---------------------------------------------------------------------------
# Disabled routes and auth dependency
# ---------------------------------------------------------------------------


def _client() -> TestClient:
    app = FastAPI()
    app.include_router(payments_endpoints.router, prefix="/billing")
    return TestClient(app)


def test_disabled_checkout_verify_and_webhook_return_404(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENTS_ENABLED", False)
    client = _client()

    checkout = client.post(
        "/billing/checkout", json={"pack_id": "starter"}
    )
    verify = client.post(
        "/billing/checkout/verify",
        json={
            "order_id": str(uuid.uuid4()),
            "provider_payment_id": "pay_1",
            "signature": "sig",
        },
    )
    webhook = client.post("/billing/webhooks/razorpay", content=b"{}")

    assert checkout.status_code == 404
    assert verify.status_code == 404
    assert webhook.status_code == 404


def test_packs_route_remains_public_when_disabled(monkeypatch):
    monkeypatch.setattr(settings, "PAYMENTS_ENABLED", False)
    client = _client()

    response = client.get("/billing/packs")

    assert response.status_code == 200
    assert response.json() == {"enabled": False, "currency": "INR", "packs": []}


async def test_checkout_auth_dependency_requires_billing_limit_and_verified_email(monkeypatch):
    user = make_user()
    user.email_verified_at = datetime.now(UTC)
    checks: list[tuple] = []

    async def fake_check(user_id, limit, namespace):
        checks.append((user_id, limit, namespace))

    monkeypatch.setattr(
        "api.v1.dependencies._auth.check_user_rate_limit", fake_check
    )
    returned = await enforce_billing_checkout_rate_limit(user)
    assert returned is user
    assert checks == [(user.id, "60/minute", "billing")]

    unverified = make_user()
    with pytest.raises(HTTPException) as raised:
        await enforce_billing_checkout_rate_limit(unverified)
    assert raised.value.status_code == 403
    assert raised.value.detail["code"] == "email_not_verified"


def test_full_router_paths_are_under_api_v1_billing():
    from server import app

    openapi_paths = set(app.openapi()["paths"])
    assert "/api/v1/billing/packs" in openapi_paths
    assert "/api/v1/billing/checkout" in openapi_paths
    assert "/api/v1/billing/checkout/verify" in openapi_paths
    assert "/api/v1/billing/webhooks/razorpay" in openapi_paths


# ---------------------------------------------------------------------------
# Webhook: signature verification before DB work, dedupe and failures
# ---------------------------------------------------------------------------


class UntouchableDB(FakeDB):
    def __init__(self) -> None:
        super().__init__(self._fail)

    def _fail(self, statement):
        raise AssertionError("database must not be touched for an invalid webhook")


def _make_request(
    body: bytes,
    *,
    headers: dict[str, str] | None = None,
    client: tuple[str, int] | None = ("127.0.0.1", 1234),
) -> Request:
    header_items = {
        "content-type": "application/json",
        "content-length": str(len(body)),
    }
    for key, value in (headers or {}).items():
        header_items[key.lower()] = value
    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": "/api/v1/billing/webhooks/razorpay",
        "raw_path": b"/api/v1/billing/webhooks/razorpay",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (key.encode("latin-1"), value.encode("latin-1"))
            for key, value in header_items.items()
        ],
        "client": client,
        "server": ("testserver", 443),
    }

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(scope, receive)


def _sign(body: bytes, secret: str) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _webhook_payloads() -> dict[str, bytes]:
    return {
        "captured": json.dumps(
            {
                "id": "evt_captured",
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_1",
                            "order_id": "order_test_1",
                            "amount": 50_000,
                            "currency": "INR",
                            "status": "captured",
                        }
                    }
                },
            }
        ).encode(),
        "failed": json.dumps(
            {
                "id": "evt_failed",
                "event": "payment.failed",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_2",
                            "order_id": "order_test_1",
                            "amount": 50_000,
                            "currency": "INR",
                            "status": "failed",
                        }
                    }
                },
            }
        ).encode(),
        "refund": json.dumps(
            {
                "id": "evt_refund",
                "event": "refund.processed",
                "payload": {
                    "refund": {
                        "entity": {
                            "id": "rfnd_1",
                            "payment_id": "pay_1",
                            "amount": 20_000,
                            "currency": "INR",
                        }
                    }
                },
            }
        ).encode(),
        "dispute": json.dumps(
            {
                "id": "evt_dispute",
                "event": "payment.dispute.lost",
                "payload": {
                    "dispute": {
                        "entity": {
                            "id": "disp_1",
                            "payment_id": "pay_1",
                            "amount": 50_000,
                            "currency": "INR",
                        }
                    }
                },
            }
        ).encode(),
        "unknown": json.dumps(
            {"id": "evt_unknown", "event": "payment.authorized"}
        ).encode(),
    }


@pytest.mark.parametrize(
    "event_name",
    ["captured", "failed", "refund", "dispute", "unknown"],
)
@pytest.mark.parametrize(
    "failure",
    ["missing_header", "wrong_secret", "tampered_body"],
)
async def test_webhook_signature_failures_return_400_before_any_db_work(
    monkeypatch, event_name, failure
):
    from services.payments.razorpay import RazorpayProvider

    provider = RazorpayProvider("rzp_test_key", "key_secret", "whsec_test")
    monkeypatch.setattr(
        payments_endpoints, "get_payment_provider", lambda: provider
    )
    body = _webhook_payloads()[event_name]
    headers = {"x-razorpay-event-id": "evt_header"}
    if failure == "wrong_secret":
        headers["x-razorpay-signature"] = _sign(body, "wrong_secret")
        request_body = body
    elif failure == "tampered_body":
        headers["x-razorpay-signature"] = _sign(body, "whsec_test")
        request_body = body + b" "
    else:
        request_body = body

    request = _make_request(request_body, headers=headers)
    db = UntouchableDB()

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.razorpay_webhook(
            request=request, db=db, provider=provider
        )

    assert raised.value.status_code == 400
    assert db.statements == []
    assert db.commits == 0


async def test_webhook_body_over_the_64kb_cap_is_413_before_parsing(monkeypatch):
    provider = FakeProvider()
    request = _make_request(b"x" * (64 * 1024 + 1))
    db = UntouchableDB()

    with pytest.raises(HTTPException) as raised:
        await payments_endpoints.razorpay_webhook(
            request=request, db=db, provider=provider
        )

    assert raised.value.status_code == 413
    assert db.statements == []


class WebhookDB(FakeDB):
    def __init__(
        self,
        *,
        inserted: bool = True,
        existing: PaymentEvent | None = None,
    ) -> None:
        super().__init__(self._route)
        self.inserted = inserted
        self.existing = existing
        self.updates: list[dict] = []

    def _route(self, statement) -> FakeResult:
        if isinstance(statement, Update):
            compiled = statement.compile()
            self.updates.append(dict(compiled.params))
            return FakeResult([])
        sql = str(statement).lower()
        if "insert" in sql and "payment_events" in sql:
            return FakeResult(["evt_captured"] if self.inserted else [])
        if "payment_events" in sql:
            return FakeResult([self.existing] if self.existing is not None else [])
        return FakeResult([])


class ParsingProvider(FakeProvider):
    def __init__(self, event: WebhookEvent) -> None:
        super().__init__()
        self.event = event

    def parse_webhook(self, raw_body, headers):
        return self.event


async def test_webhook_records_event_processes_it_and_marks_processed(monkeypatch):
    event = WebhookEvent(
        event_id="evt_captured",
        type="payment_captured",
        provider_order_id="order_test_1",
        provider_payment_id="pay_1",
        amount_paise=50_000,
        currency="INR",
    )
    provider = ParsingProvider(event)
    db = WebhookDB(inserted=True)
    processed = AsyncMock(return_value="fulfilled")
    monkeypatch.setattr(payments_endpoints, "process_webhook_event", processed)

    response = await payments_endpoints.razorpay_webhook(
        request=_make_request(b"{}"), db=db, provider=provider
    )

    assert response.status == "ok"
    processed.assert_awaited_once_with(db, "razorpay", event)
    assert len(db.updates) == 1
    assert db.commits >= 2


async def test_webhook_duplicate_processed_event_is_ignored_without_reprocessing(
    monkeypatch,
):
    event = WebhookEvent(event_id="evt_captured", type="payment_captured")
    provider = ParsingProvider(event)
    existing = PaymentEvent(
        provider="razorpay",
        event_id="evt_captured",
        event_type="payment_captured",
        processed_at=datetime.now(UTC),
    )
    db = WebhookDB(inserted=False, existing=existing)
    processed = AsyncMock(return_value="fulfilled")
    monkeypatch.setattr(payments_endpoints, "process_webhook_event", processed)

    response = await payments_endpoints.razorpay_webhook(
        request=_make_request(b"{}"), db=db, provider=provider
    )

    assert response.status == "ok"
    processed.assert_not_awaited()
    assert db.updates == []


async def test_webhook_reprocesses_an_event_whose_previous_attempt_crashed(monkeypatch):
    event = WebhookEvent(event_id="evt_captured", type="payment_captured")
    provider = ParsingProvider(event)
    existing = PaymentEvent(
        provider="razorpay",
        event_id="evt_captured",
        event_type="payment_captured",
        processed_at=None,
    )
    db = WebhookDB(inserted=False, existing=existing)
    processed = AsyncMock(return_value="fulfilled")
    monkeypatch.setattr(payments_endpoints, "process_webhook_event", processed)

    await payments_endpoints.razorpay_webhook(
        request=_make_request(b"{}"), db=db, provider=provider
    )

    processed.assert_awaited_once_with(db, "razorpay", event)
    assert len(db.updates) == 1


async def test_webhook_transient_failure_propagates_and_leaves_event_unprocessed(
    monkeypatch,
):
    event = WebhookEvent(event_id="evt_captured", type="payment_captured")
    provider = ParsingProvider(event)
    db = WebhookDB(inserted=True)
    processed = AsyncMock(side_effect=OperationalError("db down", {}, None))
    monkeypatch.setattr(payments_endpoints, "process_webhook_event", processed)

    with pytest.raises(OperationalError):
        await payments_endpoints.razorpay_webhook(
            request=_make_request(b"{}"), db=db, provider=provider
        )

    assert db.updates == []


async def test_webhook_rate_limit_uses_the_client_ip(monkeypatch):
    calls: list[str] = []

    async def record(ip: str) -> None:
        calls.append(ip)

    event = WebhookEvent(event_id="evt_ignored", type="ignored")
    provider = ParsingProvider(event)
    db = WebhookDB(inserted=True)
    processed = AsyncMock(return_value="ignored")
    monkeypatch.setattr(
        payments_endpoints, "check_payment_webhook_rate_limit", record
    )
    monkeypatch.setattr(payments_endpoints, "process_webhook_event", processed)

    await payments_endpoints.razorpay_webhook(
        request=_make_request(b"{}", client=("203.0.113.7", 5555)),
        db=db,
        provider=provider,
    )

    assert calls == ["203.0.113.7"]


# ---------------------------------------------------------------------------
# Ledger summary extension for purchases and reversals
# ---------------------------------------------------------------------------


def test_webhook_database_failure_returns_a_5xx(monkeypatch):
    from db import get_db
    from server import app

    class BrokenDB:
        async def execute(self, *args, **kwargs):
            raise OperationalError("SELECT 1", {}, Exception("connection refused"))

        async def commit(self):
            raise OperationalError("COMMIT", {}, Exception("connection refused"))

    async def broken_db():
        yield BrokenDB()

    provider = ParsingProvider(
        WebhookEvent(event_id="evt_db_down", type="ignored")
    )
    app.dependency_overrides[get_db] = broken_db
    app.dependency_overrides[payments_endpoints.get_payment_provider] = lambda: provider
    try:
        client = TestClient(app, raise_server_exceptions=False)
        response = client.post(
            "/api/v1/billing/webhooks/razorpay",
            content=b"{}",
            headers={"content-type": "application/json"},
        )
    finally:
        app.dependency_overrides.clear()

    assert 500 <= response.status_code < 600


async def test_payment_webhook_ip_limit_is_generous_and_per_ip():
    from core._limiter import (
        PAYMENT_WEBHOOK_IP_RATE_PER_MINUTE,
        _payment_webhook_ip_limiter,
        check_payment_webhook_rate_limit,
    )

    calls: list[tuple[str, str]] = []

    async def hit(item, key):
        calls.append((str(item), key))
        return True

    with patch.object(_payment_webhook_ip_limiter, "hit", new=hit):
        await check_payment_webhook_rate_limit("203.0.113.9")

    assert PAYMENT_WEBHOOK_IP_RATE_PER_MINUTE >= 300
    assert calls[0][1] == "payment-webhook-ip:203.0.113.9"
    assert "minute" in calls[0][0]


def test_purchase_and_reversal_ledger_summaries_are_readable_and_safe():
    entry = CreditLedger(
        id=1,
        user_id=uuid.uuid4(),
        kind="purchase",
        amount=50_000,
        balance_after=50_000,
        ref="pay_1",
        meta_={"reason": "Starter pack purchase", "order_id": "internal-order-id"},
        created_at=datetime.now(UTC),
    )
    summary = billing_endpoints._ledger_summary(entry)
    assert summary == "Purchased Starter pack"
    assert "internal-order-id" not in summary

    bare_name = CreditLedger(
        id=4,
        user_id=uuid.uuid4(),
        kind="purchase",
        amount=50_000,
        balance_after=50_000,
        ref="pay_2",
        meta_={"reason": "Starter purchase"},
        created_at=datetime.now(UTC),
    )
    assert billing_endpoints._ledger_summary(bare_name) == "Purchased Starter pack"

    reversal = CreditLedger(
        id=2,
        user_id=uuid.uuid4(),
        kind="reversal",
        amount=-10_000,
        balance_after=40_000,
        ref="rfnd_1",
        meta_={"reason": "Refund adjustment", "shortfall_units": 5, "secret": "x"},
        created_at=datetime.now(UTC),
    )
    assert billing_endpoints._ledger_summary(reversal) == "Refund adjustment"

    unexpected = CreditLedger(
        id=3,
        user_id=uuid.uuid4(),
        kind="reversal",
        amount=-10_000,
        balance_after=30_000,
        ref="rfnd_2",
        meta_={"reason": "raw meta value not allowed"},
        created_at=datetime.now(UTC),
    )
    assert billing_endpoints._ledger_summary(unexpected) == "Refund adjustment"
