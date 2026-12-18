"""Provider-neutral payment types and errors.

Everything outside a concrete provider adapter (endpoints, fulfilment,
reconciliation) depends only on these types. Amounts are integer paise and
currencies are ISO codes; no provider-specific payloads or SDK objects cross
this boundary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

WebhookEventType = Literal[
    "payment_captured",
    "payment_failed",
    "refund_processed",
    "dispute_lost",
    "ignored",
]


@dataclass(frozen=True, slots=True)
class ProviderOrder:
    """A provider-side order created for one local payment order."""

    provider_order_id: str
    amount_paise: int
    currency: str
    status: str = "created"


@dataclass(frozen=True, slots=True)
class ProviderPayment:
    """A provider-side payment attempt for an order."""

    provider_payment_id: str
    provider_order_id: str | None
    amount_paise: int
    currency: str
    status: str


@dataclass(frozen=True, slots=True)
class WebhookEvent:
    """A verified webhook translated into the neutral event shape.

    ``ignored`` events carry only the event id (and whatever ids the adapter
    could cheaply extract); callers record and drop them.
    """

    event_id: str
    type: WebhookEventType
    provider_order_id: str | None = None
    provider_payment_id: str | None = None
    provider_refund_id: str | None = None
    provider_dispute_id: str | None = None
    amount_paise: int | None = None
    currency: str | None = None


class PaymentProviderError(Exception):
    """The provider rejected a request or could not be reached."""


class WebhookSignatureError(PaymentProviderError):
    """A webhook was missing a signature or its signature did not match."""


class PaymentProviderPayloadError(PaymentProviderError):
    """A provider response or webhook payload was malformed."""
