"""The provider seam.

Fulfilment, endpoints and reconciliation type against this protocol. A second
provider only needs a new adapter and a settings/factory entry.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Protocol, runtime_checkable

from .types import ProviderOrder, ProviderPayment, WebhookEvent


@runtime_checkable
class PaymentProvider(Protocol):
    provider_name: str

    async def create_order(
        self,
        *,
        amount_paise: int,
        currency: str,
        receipt: str,
        notes: Mapping[str, str],
    ) -> ProviderOrder:
        """Create a provider order and return its neutral representation."""
        ...

    def verify_checkout_signature(
        self,
        *,
        provider_order_id: str,
        provider_payment_id: str,
        signature: str,
    ) -> bool:
        """Verify the signature returned by checkout for a successful payment."""
        ...

    async def fetch_payment(self, provider_payment_id: str) -> ProviderPayment:
        """Fetch one payment attempt by its provider id."""
        ...

    async def fetch_order_payments(
        self, provider_order_id: str
    ) -> list[ProviderPayment]:
        """List payment attempts for a provider order (reconciliation)."""
        ...

    def parse_webhook(
        self, raw_body: bytes, headers: Mapping[str, str]
    ) -> WebhookEvent:
        """Verify the webhook signature and parse it into a neutral event.

        Must raise ``WebhookSignatureError`` for a missing or bad signature
        before any payload field is trusted.
        """
        ...
