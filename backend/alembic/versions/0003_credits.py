"""Add credit accounts and the credit ledger.

Revision ID: 0003_credits
Revises: 0002_file_type_token_index
Create Date: 2026-12-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003_credits"
down_revision: str | None = "0002_file_type_token_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "credit_accounts",
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "balance",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("balance >= 0", name="chk_credit_accounts_balance"),
    )

    op.create_table(
        "credit_ledger",
        sa.Column(
            "id",
            sa.BigInteger(),
            sa.Identity(always=True),
            primary_key=True,
            nullable=False,
        ),
        sa.Column(
            "user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("balance_after", sa.BigInteger(), nullable=False),
        sa.Column("ref", sa.Text(), nullable=False),
        sa.Column(
            "meta",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("kind", "ref", name="uq_credit_ledger_kind_ref"),
        sa.CheckConstraint(
            "kind IN ('grant', 'purchase', 'usage', 'refund', 'adjustment')",
            name="chk_credit_ledger_kind",
        ),
        sa.CheckConstraint(
            "(kind = 'usage' AND amount <= 0) "
            "OR (kind IN ('grant', 'purchase', 'refund') AND amount >= 0) "
            "OR kind = 'adjustment'",
            name="chk_credit_ledger_amount_sign",
        ),
    )
    op.create_index(
        "idx_credit_ledger_user_id_desc",
        "credit_ledger",
        ["user_id", sa.text("id DESC")],
    )

    # Every existing user gets an account with a zero balance so the balance
    # endpoint and the settle path never have to special-case a missing row.
    op.execute(
        "INSERT INTO credit_accounts (user_id, balance) "
        "SELECT id, 0 FROM users ON CONFLICT (user_id) DO NOTHING"
    )


def downgrade() -> None:
    op.drop_index("idx_credit_ledger_user_id_desc", table_name="credit_ledger")
    op.drop_table("credit_ledger")
    op.drop_table("credit_accounts")
