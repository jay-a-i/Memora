"""Factory for the configured payment provider."""

from __future__ import annotations

from core import settings

from .provider import PaymentProvider
from .razorpay import RazorpayProvider


def build_payment_provider() -> PaymentProvider:
    """Build the configured provider from settings (never logs credentials)."""
    if settings.PAYMENT_PROVIDER == "razorpay":
        return RazorpayProvider(
            settings.RAZORPAY_KEY_ID,
            settings.RAZORPAY_KEY_SECRET,
            settings.RAZORPAY_WEBHOOK_SECRET,
        )
    raise ValueError(f"Unsupported payment provider {settings.PAYMENT_PROVIDER!r}.")
