"""Payment orders and webhook event records.

``payment_orders`` is the local source of truth for a credit purchase and
``payment_events`` deduplicates provider webhook deliveries. Only neutral
fields are stored: never raw provider payloads, card data or contact details.
Amounts are integer paise; credit units are integer stored units.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from db.models.base import Base

PAYMENT_ORDER_STATUSES = (
    "created",
    "paid",
    "failed",
    "refunded",
    "partially_refunded",
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class PaymentOrder(Base):
    __tablename__ = "payment_orders"

    id = Column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=text("gen_random_uuid()"),
    )
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    provider = Column(Text, nullable=False)
    provider_order_id = Column(Text, nullable=False)
    pack_id = Column(Text, nullable=False)
    amount_paise = Column(BigInteger, nullable=False)
    currency = Column(Text, nullable=False, default="INR", server_default=text("'INR'"))
    credit_units = Column(BigInteger, nullable=False)
    status = Column(
        Text,
        nullable=False,
        default="created",
        server_default=text("'created'"),
    )
    provider_payment_id = Column(Text, nullable=True)
    refunded_paise = Column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    reversal_shortfall_units = Column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )
    paid_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
        server_default=text("now()"),
    )
    # "meta" is reserved on the declarative base, so the attribute is renamed.
    meta_ = Column(
        "meta",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )

    __table_args__ = (
        UniqueConstraint(
            "provider",
            "provider_order_id",
            name="uq_payment_orders_provider_order",
        ),
        CheckConstraint("currency = 'INR'", name="chk_payment_orders_currency"),
        CheckConstraint(
            "status IN ('created', 'paid', 'failed', 'refunded', "
            "'partially_refunded')",
            name="chk_payment_orders_status",
        ),
        CheckConstraint(
            "amount_paise > 0", name="chk_payment_orders_amount_paise"
        ),
        CheckConstraint(
            "credit_units > 0", name="chk_payment_orders_credit_units"
        ),
        CheckConstraint(
            "refunded_paise >= 0", name="chk_payment_orders_refunded_paise"
        ),
        CheckConstraint(
            "reversal_shortfall_units >= 0",
            name="chk_payment_orders_reversal_shortfall",
        ),
        Index(
            "uq_payment_orders_provider_payment_id",
            "provider",
            "provider_payment_id",
            unique=True,
            postgresql_where=text("provider_payment_id IS NOT NULL"),
        ),
        Index(
            "idx_payment_orders_user_created",
            "user_id",
            text("created_at DESC"),
        ),
    )


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    provider = Column(Text, nullable=False)
    event_id = Column(Text, nullable=False)
    event_type = Column(Text, nullable=False)
    received_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )
    processed_at = Column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        PrimaryKeyConstraint("provider", "event_id", name="pk_payment_events"),
    )
