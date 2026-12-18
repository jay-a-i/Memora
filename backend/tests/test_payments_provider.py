"""Unit tests for the Razorpay adapter using httpx.MockTransport only."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json

import httpx
import pytest

from services.payments.razorpay import RazorpayProvider
from services.payments.types import (
    PaymentProviderError,
    PaymentProviderPayloadError,
    ProviderOrder,
    ProviderPayment,
    WebhookEvent,
    WebhookSignatureError,
)

KEY_ID = "rzp_test_fakekeyid"
KEY_SECRET = "test-key-secret"
WEBHOOK_SECRET = "test-webhook-secret"
BASE_URL = "https://api.razorpay.test"


def _provider(handler, **overrides) -> RazorpayProvider:
    kwargs = {
        "base_url": BASE_URL,
        "transport": httpx.MockTransport(handler),
        "retry_delay_seconds": 0,
        "timeout_seconds": 5,
        "connect_timeout_seconds": 2,
    }
    kwargs.update(overrides)
    return RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET, **kwargs)


def _sign(secret: str, body: bytes) -> str:
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


def _webhook(event: str, payload: dict, event_id: str = "evt_test_1") -> tuple[bytes, dict]:
    body = json.dumps(
        {"entity": "event", "event": event, "payload": payload}
    ).encode("utf-8")
    headers = {
        "X-Razorpay-Signature": _sign(WEBHOOK_SECRET, body),
        "X-Razorpay-Event-Id": event_id,
    }
    return body, headers


def test_constructor_validates_credentials_and_never_prints_them():
    with pytest.raises(ValueError):
        RazorpayProvider("", KEY_SECRET, WEBHOOK_SECRET)
    with pytest.raises(ValueError):
        RazorpayProvider(KEY_ID, "", WEBHOOK_SECRET)
    with pytest.raises(ValueError):
        RazorpayProvider(KEY_ID, KEY_SECRET, "")
    with pytest.raises(ValueError):
        RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET, timeout_seconds=0)
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    assert KEY_SECRET not in repr(provider)
    assert WEBHOOK_SECRET not in repr(provider)


async def test_create_order_sends_basic_auth_and_integer_paise():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "order_test_1",
                "entity": "order",
                "amount": 10000,
                "amount_paid": 0,
                "amount_due": 10000,
                "currency": "INR",
                "receipt": "order-local-1",
                "status": "created",
                "attempts": 0,
                "notes": {"order_id": "local-1", "pack_id": "starter"},
                "created_at": 1700000000,
            },
        )

    provider = _provider(handler)
    order = await provider.create_order(
        amount_paise=10_000,
        currency="INR",
        receipt="order-local-1",
        notes={"order_id": "local-1", "pack_id": "starter"},
    )

    assert order == ProviderOrder(
        provider_order_id="order_test_1",
        amount_paise=10_000,
        currency="INR",
        status="created",
    )
    [request] = seen
    assert request.method == "POST"
    assert str(request.url) == f"{BASE_URL}/v1/orders"
    expected_auth = base64.b64encode(f"{KEY_ID}:{KEY_SECRET}".encode()).decode()
    assert request.headers["authorization"] == f"Basic {expected_auth}"
    sent = json.loads(request.content)
    assert sent == {
        "amount": 10_000,
        "currency": "INR",
        "receipt": "order-local-1",
        "notes": {"order_id": "local-1", "pack_id": "starter"},
    }
    assert isinstance(sent["amount"], int)


async def test_create_order_validates_inputs_before_any_request():
    called = False

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        nonlocal called
        called = True
        return httpx.Response(500)

    provider = _provider(handler)
    with pytest.raises(ValueError):
        await provider.create_order(
            amount_paise=10.5, currency="INR", receipt="r", notes={}
        )
    with pytest.raises(ValueError):
        await provider.create_order(
            amount_paise=True, currency="INR", receipt="r", notes={}
        )
    with pytest.raises(ValueError):
        await provider.create_order(
            amount_paise=100, currency="INR", receipt="x" * 41, notes={}
        )
    with pytest.raises(ValueError):
        await provider.create_order(
            amount_paise=100, currency="INR", receipt="", notes={}
        )
    assert called is False


async def test_create_order_retries_once_on_connection_errors():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(
            200,
            json={
                "id": "order_retry_ok",
                "amount": 5000,
                "currency": "INR",
                "status": "created",
            },
        )

    provider = _provider(handler)
    order = await provider.create_order(
        amount_paise=5000, currency="INR", receipt="receipt-1", notes={}
    )
    assert order.provider_order_id == "order_retry_ok"
    assert calls == 2


async def test_create_order_gives_up_after_two_connection_attempts():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("refused", request=request)

    provider = _provider(handler)
    with pytest.raises(PaymentProviderError):
        await provider.create_order(
            amount_paise=5000, currency="INR", receipt="receipt-1", notes={}
        )
    assert calls == 2


async def test_read_timeouts_are_not_retried():
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("slow", request=request)

    provider = _provider(handler)
    with pytest.raises(PaymentProviderError):
        await provider.create_order(
            amount_paise=5000, currency="INR", receipt="receipt-1", notes={}
        )
    assert calls == 1


async def test_provider_errors_never_leak_the_response_body_or_secrets(caplog):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            text="provider body with secret-looking data: db_secret",
        )

    provider = _provider(handler)
    with caplog.at_level("WARNING", logger="services.payments.razorpay"):
        with pytest.raises(PaymentProviderError) as excinfo:
            await provider.create_order(
                amount_paise=5000, currency="INR", receipt="receipt-1", notes={}
            )
    message = str(excinfo.value)
    assert "401" in message
    assert "db_secret" not in message
    assert KEY_SECRET not in message
    assert WEBHOOK_SECRET not in message
    assert all(
        "db_secret" not in record.getMessage() for record in caplog.records
    )


async def test_malformed_provider_response_raises_payload_error():
    provider = _provider(lambda request: httpx.Response(200, text="not json"))
    with pytest.raises(PaymentProviderPayloadError):
        await provider.fetch_payment("pay_test_1")


async def test_fetch_payment_parses_the_neutral_payment():
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "id": "pay_test_1",
                "entity": "payment",
                "amount": 25000,
                "currency": "INR",
                "status": "captured",
                "order_id": "order_test_1",
                "method": "card",
                "email": "should-not-leak@example.com",
            },
        )

    provider = _provider(handler)
    payment = await provider.fetch_payment("pay_test_1")
    assert payment == ProviderPayment(
        provider_payment_id="pay_test_1",
        provider_order_id="order_test_1",
        amount_paise=25_000,
        currency="INR",
        status="captured",
    )
    [request] = seen
    assert request.method == "GET"
    assert str(request.url) == f"{BASE_URL}/v1/payments/pay_test_1"


async def test_fetch_payment_rejects_missing_required_fields():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"id": "pay_test_1", "amount": 100, "currency": "INR"},
        )

    provider = _provider(handler)
    with pytest.raises(PaymentProviderPayloadError):
        await provider.fetch_payment("pay_test_1")


async def test_fetch_order_payments_returns_all_attempts():
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == f"{BASE_URL}/v1/orders/order_test_1/payments"
        return httpx.Response(
            200,
            json={
                "entity": "collection",
                "count": 2,
                "items": [
                    {
                        "id": "pay_failed",
                        "entity": "payment",
                        "amount": 10000,
                        "currency": "INR",
                        "status": "failed",
                        "order_id": "order_test_1",
                    },
                    {
                        "id": "pay_ok",
                        "entity": "payment",
                        "amount": 10000,
                        "currency": "INR",
                        "status": "captured",
                        "order_id": "order_test_1",
                    },
                ],
            },
        )

    provider = _provider(handler)
    payments = await provider.fetch_order_payments("order_test_1")
    assert [payment.provider_payment_id for payment in payments] == [
        "pay_failed",
        "pay_ok",
    ]
    assert [payment.status for payment in payments] == ["failed", "captured"]


def test_checkout_signature_verification_uses_hmac_and_compare_digest(monkeypatch):
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    expected = hmac.new(
        KEY_SECRET.encode("utf-8"),
        b"order_test_1|pay_test_1",
        hashlib.sha256,
    ).hexdigest()

    calls: list[tuple] = []
    real_compare = hmac.compare_digest

    def recording_compare(left, right):
        calls.append((left, right))
        return real_compare(left, right)

    monkeypatch.setattr(
        "services.payments.razorpay.hmac.compare_digest", recording_compare
    )

    assert provider.verify_checkout_signature(
        provider_order_id="order_test_1",
        provider_payment_id="pay_test_1",
        signature=expected,
    )
    assert not provider.verify_checkout_signature(
        provider_order_id="order_test_1",
        provider_payment_id="pay_other",
        signature=expected,
    )
    assert not provider.verify_checkout_signature(
        provider_order_id="order_test_1",
        provider_payment_id="pay_test_1",
        signature="",
    )
    assert not provider.verify_checkout_signature(
        provider_order_id="order_test_1",
        provider_payment_id="pay_test_1",
        signature="not-a-signature",
    )
    assert calls and all(len(pair) == 2 for pair in calls)


def test_parse_webhook_payment_captured_maps_to_neutral_event(monkeypatch):
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "payment.captured",
        {
            "payment": {
                "entity": {
                    "id": "pay_test_1",
                    "entity": "payment",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": "order_test_1",
                    "email": "never-store@example.com",
                    "contact": "+910000000000",
                }
            }
        },
    )

    calls: list[tuple] = []
    real_compare = hmac.compare_digest
    monkeypatch.setattr(
        "services.payments.razorpay.hmac.compare_digest",
        lambda left, right: calls.append((left, right)) or real_compare(left, right),
    )

    event = provider.parse_webhook(body, headers)
    assert event == WebhookEvent(
        event_id="evt_test_1",
        type="payment_captured",
        provider_order_id="order_test_1",
        provider_payment_id="pay_test_1",
        amount_paise=10_000,
        currency="INR",
    )
    assert calls


def test_parse_webhook_accepts_lowercase_headers_and_payload_event_id():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body = json.dumps(
        {
            "id": "evt_from_body",
            "event": "payment.captured",
            "payload": {
                "payment": {
                    "entity": {
                        "id": "pay_test_1",
                        "amount": 100,
                        "currency": "INR",
                        "status": "captured",
                        "order_id": "order_test_1",
                    }
                }
            },
        }
    ).encode("utf-8")
    headers = {"x-razorpay-signature": _sign(WEBHOOK_SECRET, body)}
    event = provider.parse_webhook(body, headers)
    assert event.event_id == "evt_from_body"
    assert event.type == "payment_captured"


def test_parse_webhook_order_paid_uses_payment_entity():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "order.paid",
        {
            "payment": {
                "entity": {
                    "id": "pay_test_2",
                    "amount": 20000,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": "order_test_2",
                }
            },
            "order": {
                "entity": {
                    "id": "order_test_2",
                    "amount": 20000,
                    "currency": "INR",
                    "status": "paid",
                }
            },
        },
    )
    event = provider.parse_webhook(body, headers)
    assert event.type == "payment_captured"
    assert event.provider_order_id == "order_test_2"
    assert event.provider_payment_id == "pay_test_2"
    assert event.amount_paise == 20_000


def test_parse_webhook_order_paid_can_fall_back_to_order_entity_id():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "order.paid",
        {
            "payment": {
                "entity": {
                    "id": "pay_test_2",
                    "amount": 20000,
                    "currency": "INR",
                    "status": "captured",
                }
            },
            "order": {"entity": {"id": "order_from_order"}},
        },
    )
    event = provider.parse_webhook(body, headers)
    assert event.provider_order_id == "order_from_order"


def test_parse_webhook_payment_failed():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "payment.failed",
        {
            "payment": {
                "entity": {
                    "id": "pay_failed",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "failed",
                    "order_id": "order_test_1",
                }
            }
        },
    )
    event = provider.parse_webhook(body, headers)
    assert event == WebhookEvent(
        event_id="evt_test_1",
        type="payment_failed",
        provider_order_id="order_test_1",
        provider_payment_id="pay_failed",
        amount_paise=10_000,
        currency="INR",
    )


def test_parse_webhook_refund_processed():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "refund.processed",
        {
            "refund": {
                "entity": {
                    "id": "rfnd_test_1",
                    "amount": 5000,
                    "currency": "INR",
                    "payment_id": "pay_test_1",
                    "status": "processed",
                }
            },
            "payment": {
                "entity": {
                    "id": "pay_test_1",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": "order_test_1",
                }
            },
        },
    )
    event = provider.parse_webhook(body, headers)
    assert event == WebhookEvent(
        event_id="evt_test_1",
        type="refund_processed",
        provider_order_id="order_test_1",
        provider_payment_id="pay_test_1",
        provider_refund_id="rfnd_test_1",
        amount_paise=5000,
        currency="INR",
    )


def test_parse_webhook_dispute_lost():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "payment.dispute.lost",
        {
            "payment": {
                "entity": {
                    "id": "pay_test_1",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": "order_test_1",
                }
            },
            "dispute": {
                "entity": {
                    "id": "disp_test_1",
                    "payment_id": "pay_test_1",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "lost",
                }
            },
        },
    )
    event = provider.parse_webhook(body, headers)
    assert event == WebhookEvent(
        event_id="evt_test_1",
        type="dispute_lost",
        provider_order_id="order_test_1",
        provider_payment_id="pay_test_1",
        provider_dispute_id="disp_test_1",
        amount_paise=10_000,
        currency="INR",
    )


def test_parse_webhook_unknown_event_is_ignored():
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "payment.authorized",
        {"payment": {"entity": {"id": "pay_test_1"}}},
        event_id="evt_ignored",
    )
    event = provider.parse_webhook(body, headers)
    assert event == WebhookEvent(event_id="evt_ignored", type="ignored")

    body, headers = _webhook("payment.dispute.created", {}, event_id="evt_ignored_2")
    assert provider.parse_webhook(body, headers).type == "ignored"


@pytest.mark.parametrize(
    "mutation",
    ["wrong_secret", "tampered_body", "missing_header", "empty_header"],
)
def test_webhook_signature_failures_raise_before_parsing(mutation):
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    body, headers = _webhook(
        "payment.captured",
        {
            "payment": {
                "entity": {
                    "id": "pay_test_1",
                    "amount": 10000,
                    "currency": "INR",
                    "status": "captured",
                    "order_id": "order_test_1",
                }
            }
        },
    )
    if mutation == "wrong_secret":
        headers["X-Razorpay-Signature"] = _sign("wrong-secret", body)
    elif mutation == "tampered_body":
        body = body.replace(b"10000", b"10001")
    elif mutation == "missing_header":
        del headers["X-Razorpay-Signature"]
    else:
        headers["X-Razorpay-Signature"] = ""

    # Deliberately invalid JSON too: signature verification must happen first.
    if mutation in ("missing_header", "wrong_secret"):
        body = b"{not json"

    with pytest.raises(WebhookSignatureError) as excinfo:
        provider.parse_webhook(body, headers)
    message = str(excinfo.value)
    assert WEBHOOK_SECRET not in message
    assert KEY_SECRET not in message


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b'{"event": "payment.captured"}',
        b'{"id": "evt_1"}',
        json.dumps(
            {
                "id": "evt_1",
                "event": "payment.captured",
                "payload": {},
            }
        ).encode(),
        json.dumps(
            {
                "id": "evt_1",
                "event": "payment.captured",
                "payload": {
                    "payment": {
                        "entity": {
                            "id": "pay_1",
                            "amount": 100,
                            "currency": "INR",
                            "status": "captured",
                        }
                    }
                },
            }
        ).encode(),
    ],
)
def test_malformed_signed_webhooks_raise_payload_error(body):
    provider = RazorpayProvider(KEY_ID, KEY_SECRET, WEBHOOK_SECRET)
    headers = {
        "X-Razorpay-Signature": _sign(WEBHOOK_SECRET, body),
        "X-Razorpay-Event-Id": "evt_1",
    }
    with pytest.raises(PaymentProviderPayloadError):
        provider.parse_webhook(body, headers)
