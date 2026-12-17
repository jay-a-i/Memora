"""Razorpay adapter built on httpx (no Razorpay SDK dependency).

Verified against the current Razorpay docs (December 2026):

* Orders: ``POST https://api.razorpay.com/v1/orders`` with HTTP Basic auth,
  JSON ``amount`` (integer paise), ``currency`` (INR), ``receipt`` (<= 40
  chars) and ``notes``; the response entity has ``id``, ``amount``,
  ``currency`` and ``status``.
* Checkout signature: hex HMAC-SHA256 of
  ``"<razorpay_order_id>|<razorpay_payment_id>"`` keyed with the key secret.
* Webhook signature: ``X-Razorpay-Signature`` is hex HMAC-SHA256 of the raw
  request body keyed with the webhook secret. Duplicate deliveries share the
  ``X-Razorpay-Event-Id`` header.
* Events: ``payment.captured``, ``order.paid``, ``payment.failed``,
  ``refund.processed`` and ``payment.dispute.lost`` (Razorpay also documents
  ``payment.dispute.created``/``won``/``closed``; those are ignored).
* Payment status values include ``created``, ``authorized``, ``captured``,
  ``refunded`` and ``failed``; payment entities carry ``id``, ``order_id``,
  ``amount``, ``currency`` and ``status``.
* Order payments: ``GET /v1/orders/:id/payments`` returns
  ``{"entity": "collection", "count": n, "items": [...]}``.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

import httpx

from .types import (
    PaymentProviderError,
    PaymentProviderPayloadError,
    ProviderOrder,
    ProviderPayment,
    WebhookEvent,
    WebhookSignatureError,
)

logger = logging.getLogger(__name__)

RAZORPAY_API_BASE_URL = "https://api.razorpay.com"
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5.0
DEFAULT_RETRY_DELAY_SECONDS = 0.25


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise PaymentProviderPayloadError(
            f"Provider payload is missing {key!r}."
        )
    return value.strip()


def _optional_str(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _require_amount(data: Mapping[str, Any]) -> int:
    value = data.get("amount")
    if not _is_int(value) or value <= 0:
        raise PaymentProviderPayloadError("Provider payload has an invalid amount.")
    return int(value)


def _require_currency(data: Mapping[str, Any]) -> str:
    value = data.get("currency")
    if not isinstance(value, str) or not value.strip():
        raise PaymentProviderPayloadError("Provider payload has an invalid currency.")
    return value.strip().upper()


def _header(headers: Mapping[str, str], name: str) -> str | None:
    wanted = name.lower()
    for key, value in headers.items():
        if key.lower() == wanted:
            return value
    return None


class RazorpayProvider:
    """Razorpay implementation of :class:`PaymentProvider`."""

    provider_name = "razorpay"

    def __init__(
        self,
        key_id: str,
        key_secret: str,
        webhook_secret: str,
        *,
        base_url: str = RAZORPAY_API_BASE_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
        retry_delay_seconds: float = DEFAULT_RETRY_DELAY_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not key_id or not key_secret or not webhook_secret:
            raise ValueError("Razorpay key id, key secret and webhook secret are required.")
        if timeout_seconds <= 0 or connect_timeout_seconds <= 0:
            raise ValueError("Razorpay timeouts must be positive.")
        if retry_delay_seconds < 0:
            raise ValueError("Razorpay retry delay cannot be negative.")
        self._key_id = key_id
        self._key_secret = key_secret
        self._webhook_secret = webhook_secret
        self._base_url = base_url.rstrip("/")
        self._timeout = httpx.Timeout(
            timeout_seconds, connect=connect_timeout_seconds
        )
        self._retry_delay_seconds = retry_delay_seconds
        self._transport = transport

    def __repr__(self) -> str:  # never expose secrets through logs/debuggers
        return f"RazorpayProvider(base_url={self._base_url!r})"

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            auth=(self._key_id, self._key_secret),
            timeout=self._timeout,
            headers={"Accept": "application/json"},
            transport=self._transport,
        )

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Call the Razorpay API with explicit timeouts and one connect retry.

        Retry only connection-establishment errors: the request never reached
        Razorpay, so a retry cannot create a duplicate order. No response body
        or credential is ever included in an exception or log line.
        """
        attempts = 2
        response: httpx.Response | None = None
        for attempt in range(attempts):
            try:
                async with self._client() as client:
                    response = await client.request(
                        method,
                        f"{self._base_url}{path}",
                        json=json_body,
                    )
                break
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if attempt == attempts - 1:
                    logger.warning(
                        "Razorpay connection failed method=%s path=%s",
                        method,
                        path,
                    )
                    raise PaymentProviderError(
                        "Payment provider connection failed."
                    ) from None
                await asyncio.sleep(self._retry_delay_seconds)
            except httpx.HTTPError as exc:
                logger.warning(
                    "Razorpay request failed method=%s path=%s error=%s",
                    method,
                    path,
                    type(exc).__name__,
                )
                raise PaymentProviderError(
                    "Payment provider request failed."
                ) from None

        if response is None:  # pragma: no cover - the loop returns or raises
            raise PaymentProviderError("Payment provider request failed.")

        if response.status_code >= 400:
            logger.warning(
                "Razorpay returned HTTP %s method=%s path=%s",
                response.status_code,
                method,
                path,
            )
            raise PaymentProviderError(
                f"Payment provider returned HTTP {response.status_code}."
            )

        try:
            data = response.json()
        except ValueError:
            logger.warning(
                "Razorpay returned a non-JSON response method=%s path=%s",
                method,
                path,
            )
            raise PaymentProviderPayloadError(
                "Payment provider returned a malformed response."
            ) from None
        if not isinstance(data, dict):
            raise PaymentProviderPayloadError(
                "Payment provider returned a malformed response."
            )
        return data

    def _parse_order(self, data: Mapping[str, Any]) -> ProviderOrder:
        status = data.get("status")
        return ProviderOrder(
            provider_order_id=_require_str(data, "id"),
            amount_paise=_require_amount(data),
            currency=_require_currency(data),
            status=status.strip() if isinstance(status, str) and status.strip() else "created",
        )

    def _parse_payment(self, data: Mapping[str, Any]) -> ProviderPayment:
        status = _require_str(data, "status")
        return ProviderPayment(
            provider_payment_id=_require_str(data, "id"),
            provider_order_id=_optional_str(data, "order_id"),
            amount_paise=_require_amount(data),
            currency=_require_currency(data),
            status=status,
        )

    async def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: Mapping[str, str],
    ) -> ProviderOrder:
        if not _is_int(amount_paise) or amount_paise <= 0:
            raise ValueError("amount_paise must be a positive integer.")
        receipt_text = str(receipt).strip()
        if not receipt_text or len(receipt_text) > 40:
            raise ValueError("receipt must be 1-40 characters.")
        if not currency.strip():
            raise ValueError("currency is required.")
        body: dict[str, Any] = {
            "amount": amount_paise,
            "currency": currency.strip().upper(),
            "receipt": receipt_text,
            "notes": {str(key): str(value) for key, value in notes.items()},
        }
        data = await self._request("POST", "/v1/orders", json_body=body)
        return self._parse_order(data)

    def verify_checkout_signature(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: str,
        signature: str,
    ) -> bool:
        if (
            not provider_order_id
            or not provider_payment_id
            or not isinstance(signature, str)
            or not signature.strip()
        ):
            return False
        message = f"{provider_order_id}|{provider_payment_id}".encode("utf-8")
        expected = hmac.new(
            self._key_secret.encode("utf-8"), message, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature.strip().lower())

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        if not provider_payment_id.strip():
            raise ValueError("provider_payment_id is required.")
        path = f"/v1/payments/{quote(provider_payment_id.strip(), safe='')}"
        data = await self._request("GET", path)
        return self._parse_payment(data)

    async def fetch_order_payments(
        self, provider_order_id: str
    ) -> list[ProviderPayment]:
        if not provider_order_id.strip():
            raise ValueError("provider_order_id is required.")
        path = (
            f"/v1/orders/{quote(provider_order_id.strip(), safe='')}/payments"
        )
        data = await self._request("GET", path)
        items = data.get("items")
        if not isinstance(items, list):
            raise PaymentProviderPayloadError(
                "Provider payload is missing payment items."
            )
        return [
            self._parse_payment(item)
            for item in items
            if isinstance(item, dict)
        ]

    def _verify_webhook_signature(self, raw_body: bytes, signature: str | None) -> bool:
        if not isinstance(signature, str) or not signature.strip():
            return False
        expected = hmac.new(
            self._webhook_secret.encode("utf-8"), raw_body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature.strip().lower())

    def parse_webhook(
        self, raw_body: bytes, headers: Mapping[str, str]
    ) -> WebhookEvent:
        signature = _header(headers, "X-Razorpay-Signature")
        # Verify before parsing: no unauthenticated byte influences the event.
        if not self._verify_webhook_signature(raw_body, signature):
            raise WebhookSignatureError("Invalid webhook signature.")

        try:
            payload = json.loads(raw_body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise PaymentProviderPayloadError(
                "Malformed webhook payload."
            ) from None
        if not isinstance(payload, dict):
            raise PaymentProviderPayloadError("Malformed webhook payload.")

        event_name = payload.get("event")
        if not isinstance(event_name, str) or not event_name.strip():
            raise PaymentProviderPayloadError(
                "Webhook payload is missing the event name."
            )
        event_name = event_name.strip()

        event_id = _header(headers, "X-Razorpay-Event-Id") or payload.get("id")
        if not isinstance(event_id, str) or not event_id.strip():
            raise PaymentProviderPayloadError(
                "Webhook payload is missing the event id."
            )
        event_id = event_id.strip()

        if event_name in ("payment.captured", "order.paid"):
            payment = self._section_entity(payload, "payment")
            order_id = _optional_str(payment, "order_id")
            if order_id is None and event_name == "order.paid":
                order = self._section_entity(payload, "order")
                order_id = _optional_str(order, "id")
            if order_id is None:
                raise PaymentProviderPayloadError(
                    "Webhook payment is missing its order id."
                )
            return WebhookEvent(
                event_id=event_id,
                type="payment_captured",
                provider_order_id=order_id,
                provider_payment_id=_require_str(payment, "id"),
                amount_paise=_require_amount(payment),
                currency=_require_currency(payment),
            )

        if event_name == "payment.failed":
            payment = self._section_entity(payload, "payment")
            return WebhookEvent(
                event_id=event_id,
                type="payment_failed",
                provider_order_id=_optional_str(payment, "order_id"),
                provider_payment_id=_require_str(payment, "id"),
                amount_paise=_require_amount(payment),
                currency=_require_currency(payment),
            )

        if event_name == "refund.processed":
            refund = self._section_entity(payload, "refund")
            payment = self._optional_section_entity(payload, "payment")
            payment_id = _optional_str(refund, "payment_id")
            if payment_id is None and payment is not None:
                payment_id = _optional_str(payment, "id")
            if payment_id is None:
                raise PaymentProviderPayloadError(
                    "Refund webhook is missing its payment id."
                )
            return WebhookEvent(
                event_id=event_id,
                type="refund_processed",
                provider_order_id=(
                    _optional_str(payment, "order_id") if payment else None
                ),
                provider_payment_id=payment_id,
                provider_refund_id=_require_str(refund, "id"),
                amount_paise=_require_amount(refund),
                currency=_require_currency(refund),
            )

        if event_name == "payment.dispute.lost":
            dispute = self._section_entity(payload, "dispute")
            payment = self._optional_section_entity(payload, "payment")
            payment_id = _optional_str(dispute, "payment_id")
            if payment_id is None and payment is not None:
                payment_id = _optional_str(payment, "id")
            if payment_id is None:
                raise PaymentProviderPayloadError(
                    "Dispute webhook is missing its payment id."
                )
            return WebhookEvent(
                event_id=event_id,
                type="dispute_lost",
                provider_order_id=(
                    _optional_str(payment, "order_id") if payment else None
                ),
                provider_payment_id=payment_id,
                provider_dispute_id=_require_str(dispute, "id"),
                amount_paise=_require_amount(dispute),
                currency=_require_currency(dispute),
            )

        # Every other event (including undisputed dispute lifecycle events) is
        # acknowledged and ignored by the caller.
        return WebhookEvent(event_id=event_id, type="ignored")

    @staticmethod
    def _section_entity(payload: Mapping[str, Any], name: str) -> dict[str, Any]:
        section = payload.get("payload")
        if not isinstance(section, dict):
            raise PaymentProviderPayloadError("Webhook payload is missing payload.")
        wrapper = section.get(name)
        if not isinstance(wrapper, dict):
            raise PaymentProviderPayloadError(
                f"Webhook payload is missing the {name} entity."
            )
        entity = wrapper.get("entity")
        if not isinstance(entity, dict):
            raise PaymentProviderPayloadError(
                f"Webhook payload is missing the {name} entity."
            )
        return entity

    @classmethod
    def _optional_section_entity(
        cls, payload: Mapping[str, Any], name: str
    ) -> dict[str, Any] | None:
        try:
            return cls._section_entity(payload, name)
        except PaymentProviderPayloadError:
            return None
