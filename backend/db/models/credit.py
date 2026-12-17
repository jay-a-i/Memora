"""Credit accounts and the append-only credit ledger.

Amounts are integer credit units. A negative amount is a charge, a positive
amount is a credit. ``credit_accounts.balance`` is the authoritative balance
and the ledger is the audit trail; the two must always agree.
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
    Identity,
    Index,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from db.models.base import Base

CREDIT_LEDGER_KINDS = (
    "grant",
    "purchase",
    "usage",
    "refund",
    "adjustment",
    "reversal",
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class CreditAccount(Base):
    __tablename__ = "credit_accounts"

    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    balance = Column(
        BigInteger,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    updated_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
        onupdate=_utcnow,
    )

    __table_args__ = (
        CheckConstraint("balance >= 0", name="chk_credit_accounts_balance"),
    )


class CreditLedger(Base):
    __tablename__ = "credit_ledger"

    id = Column(BigInteger, Identity(always=True), primary_key=True)
    user_id = Column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind = Column(Text, nullable=False)
    # Signed: usage and reversals are negative, grants and refunds positive.
    amount = Column(BigInteger, nullable=False)
    balance_after = Column(BigInteger, nullable=False)
    ref = Column(Text, nullable=False)
    # "meta" is reserved on the declarative base, so the attribute is renamed.
    meta_ = Column(
        "meta",
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    created_at = Column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        server_default=text("now()"),
    )

    __table_args__ = (
        UniqueConstraint("kind", "ref", name="uq_credit_ledger_kind_ref"),
        CheckConstraint(
            "kind IN ('grant', 'purchase', 'usage', 'refund', 'adjustment', "
            "'reversal')",
            name="chk_credit_ledger_kind",
        ),
        CheckConstraint(
            "(kind IN ('usage', 'reversal') AND amount <= 0) "
            "OR (kind IN ('grant', 'purchase', 'refund') AND amount >= 0) "
            "OR kind = 'adjustment'",
            name="chk_credit_ledger_amount_sign",
        ),
        Index("idx_credit_ledger_user_id_desc", "user_id", text("id DESC")),
    )
