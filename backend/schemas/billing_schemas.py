"""Billing and admin credit schemas.

Amounts are always integer credit units. The ``*_credits`` strings are the
user-facing decimal representation produced by ``credits_as_text`` so a client
never has to do floating-point maths on a stored unit count.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

CreditLedgerKind = Literal[
    "grant", "purchase", "usage", "refund", "adjustment", "reversal"
]


class BalanceResponse(BaseModel):
    balance_units: int
    balance_credits: str


class LedgerEntryResponse(BaseModel):
    id: int
    kind: CreditLedgerKind
    # Signed: usage is negative, grants and refunds are positive.
    amount_units: int
    amount_credits: str
    balance_after_units: int
    balance_after_credits: str
    # A whitelisted description derived from the row; never the raw meta JSON.
    summary: str
    # Provider payment/refund id for purchases and reversals only. Omitted from
    # usage, grant, refund and adjustment payloads.
    reference: str | None = None
    created_at: datetime


class LedgerResponse(BaseModel):
    entries: list[LedgerEntryResponse]
    # Pass as ``before_id`` to fetch the next older page; None means the end.
    next_before_id: int | None = None


class AdminCreditGrantRequest(BaseModel):
    user_id: UUID
    units: int = Field(..., gt=0, description="Positive credit units to grant")
    reason: str = Field(..., min_length=1, max_length=500)
    idempotency_key: str = Field(..., min_length=1, max_length=255)

    @field_validator("reason", "idempotency_key")
    @classmethod
    def strip_and_require_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class AdminCreditGrantResponse(BaseModel):
    user_id: UUID
    # For a repeated idempotency key this is the original amount, not the
    # amount in the retried request.
    granted_units: int
    balance_units: int
    balance_credits: str


class CreditPackResponse(BaseModel):
    id: str
    name: str
    price_paise: int
    # Preformatted INR display string derived from the integer paise amount.
    price_display: str
    credits: int


class CreditPacksResponse(BaseModel):
    enabled: bool
    currency: str
    packs: list[CreditPackResponse]


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pack_id: str = Field(..., min_length=1, max_length=64)

    @field_validator("pack_id")
    @classmethod
    def strip_and_require_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class CheckoutResponse(BaseModel):
    order_id: UUID
    provider: str
    provider_order_id: str
    key_id: str
    amount_paise: int
    currency: str
    pack_name: str
    prefill_email: str


class CheckoutVerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_id: UUID
    provider_payment_id: str = Field(..., min_length=1, max_length=255)
    signature: str = Field(..., min_length=1, max_length=512)

    @field_validator("provider_payment_id", "signature")
    @classmethod
    def strip_and_require_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class CheckoutVerifyResponse(BaseModel):
    status: Literal["paid", "pending"]
    balance_units: int | None = None
    balance_credits: str | None = None


class WebhookResponse(BaseModel):
    status: str = "ok"
