"""Constrain document file types and index auth-token lookups.

``file_type`` is stored without the leading dot (``pdf`` for ``.pdf``), so the
constraint matches ``ALLOWED_EXTENSIONS`` with the dot stripped. Existing rows
outside the list make this migration fail rather than silently keeping data the
application cannot produce.

Revision ID: 0002_file_type_token_index
Revises: 0001_baseline
Create Date: 2026-12-10
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# Keep revision ids at 32 characters or fewer: alembic_version.version_num
# is VARCHAR(32) and a longer id fails every upgrade.
revision: str = "0002_file_type_token_index"
down_revision: str | None = "0001_baseline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_check_constraint(
        "chk_documents_file_type",
        "documents",
        "file_type IN ('pdf', 'txt', 'md', 'docx')",
    )
    op.create_index("idx_auth_tokens_user_id", "auth_tokens", ["user_id"])


def downgrade() -> None:
    op.drop_index("idx_auth_tokens_user_id", table_name="auth_tokens")
    op.drop_constraint("chk_documents_file_type", "documents", type_="check")
