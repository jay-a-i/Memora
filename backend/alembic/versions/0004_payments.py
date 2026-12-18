"""Add payment orders, webhook events and the reversal ledger kind.

Revision ID: 0004_payments
Revises: 0003_credits
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004_payments"
down_revision: str | None = "0003_credits"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace_ledger_checks(*, include_reversal: bool) -> None:
    op.drop_constraint("chk_credit_ledger_amount_sign", "credit_ledger", type_="check")
    op.drop_constraint("chk_credit_ledger_kind", "credit_ledger", type_="check")
    if include_reversal:
        kind_sql = (
            "kind IN ('grant', 'purchase', 'usage', 'refund', "
            "'adjustment', 'reversal')"
        )
        sign_sql = (
            "(kind IN ('usage', 'reversal') AND amount <= 0) "
            "OR (kind IN ('grant', 'purchase', 'refund') AND amount >= 0) "
            "OR kind = 'adjustment'"
        )
    else:
        kind_sql = (
            "kind IN ('grant', 'purchase', 'usage', 'refund', 'adjustment')"
        )
        sign_sql = (
            "(kind = 'usage' AND amount <= 0) "
            "OR (kind IN ('grant', 'purchase', 'refund') AND amount >= 0) "
            "OR kind = 'adjustment'"
        )
    op.create_check_constraint("chk_credit_ledger_kind", "credit_ledger", kind_sql)
    op.create_check_constraint(
        "chk_credit_ledger_amount_sign", "credit_ledger", sign_sql
    )


def upgrade() -> None:
    # Existing 0003 rows all satisfy the new constraints; the reversal kind is
    # additive and amount <= 0 keeps the balance/ledger invariant intact.
    _replace_ledger_checks(include_reversal=True)

    op.create_table(
        "payment_orders",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("provider_order_id", sa.Text(), nullable=False),
        sa.Column("pack_id", sa.Text(), nullable=False),
        sa.Column("amount_paise", sa.BigInteger(), nullable=False),
        sa.Column(
            "currency",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'INR'"),
        ),
        sa.Column("credit_units", sa.BigInteger(), nullable=False),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'created'"),
        ),
        sa.Column("provider_payment_id", sa.Text(), nullable=True),
        sa.Column(
            "refunded_paise",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "reversal_shortfall_units",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "meta",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.UniqueConstraint(
            "provider",
            "provider_order_id",
            name="uq_payment_orders_provider_order",
        ),
        sa.CheckConstraint(
            "currency = 'INR'", name="chk_payment_orders_currency"
        ),
        sa.CheckConstraint(
            "status IN ('created', 'paid', 'failed', 'refunded', "
            "'partially_refunded')",
            name="chk_payment_orders_status",
        ),
        sa.CheckConstraint(
            "amount_paise > 0", name="chk_payment_orders_amount_paise"
        ),
        sa.CheckConstraint(
            "credit_units > 0", name="chk_payment_orders_credit_units"
        ),
        sa.CheckConstraint(
            "refunded_paise >= 0", name="chk_payment_orders_refunded_paise"
        ),
        sa.CheckConstraint(
            "reversal_shortfall_units >= 0",
            name="chk_payment_orders_reversal_shortfall",
        ),
    )
    op.create_index(
        "uq_payment_orders_provider_payment_id",
        "payment_orders",
        ["provider", "provider_payment_id"],
        unique=True,
        postgresql_where=sa.text("provider_payment_id IS NOT NULL"),
    )
    op.create_index(
        "idx_payment_orders_user_created",
        "payment_orders",
        ["user_id", sa.text("created_at DESC")],
    )

    op.create_table(
        "payment_events",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("event_id", sa.Text(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("provider", "event_id", name="pk_payment_events"),
    )


def downgrade() -> None:
    op.drop_table("payment_events")
    op.drop_index("idx_payment_orders_user_created", table_name="payment_orders")
    op.drop_index(
        "uq_payment_orders_provider_payment_id", table_name="payment_orders"
    )
    op.drop_table("payment_orders")
    # Restoring the 0003 checks fails loudly if reversal rows exist; deleting
    # ledger history silently would break the append-only audit trail.
    _replace_ledger_checks(include_reversal=False)
