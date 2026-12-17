"""Unit checks for the credit tables without a database.

The behavioural SQL (constraints, idempotency, clamping) is covered by the
integration tests; these checks fail fast if the models, exports or the
migration chain drift.
"""

from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, UniqueConstraint

from db import CREDIT_LEDGER_KINDS, CreditAccount, CreditLedger

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
SCHEMA_SQL = BACKEND_DIR / "db" / "schema.sql"


def _scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))


def test_credit_models_are_exported_with_the_documented_columns():
    assert CREDIT_LEDGER_KINDS == (
        "grant",
        "purchase",
        "usage",
        "refund",
        "adjustment",
        "reversal",
    )
    assert set(CreditAccount.__table__.columns.keys()) == {"user_id", "balance", "updated_at"}
    assert set(CreditLedger.__table__.columns.keys()) == {
        "id",
        "user_id",
        "kind",
        "amount",
        "balance_after",
        "ref",
        "meta",
        "created_at",
    }
    assert CreditLedger.meta_.name == "meta"


def test_credit_tables_are_in_the_migration_head_chain():
    scripts = _scripts()
    assert [revision.revision for revision in scripts.walk_revisions()][0] == "0004_payments"
    revision = scripts.get_revision("0004_payments")
    assert revision.down_revision == "0003_credits"
    credits = scripts.get_revision("0003_credits")
    assert credits.down_revision == "0002_file_type_token_index"


def test_schema_sql_contains_the_same_credit_objects():
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    for fragment in (
        "CREATE TABLE IF NOT EXISTS credit_accounts",
        "CREATE TABLE IF NOT EXISTS credit_ledger",
        "chk_credit_accounts_balance",
        "chk_credit_ledger_kind",
        "chk_credit_ledger_amount_sign",
        "'adjustment', 'reversal'",
        "(kind IN ('usage', 'reversal') AND amount <= 0)",
        "uq_credit_ledger_kind_ref",
        "idx_credit_ledger_user_id_desc",
    ):
        assert fragment in sql


def test_ledger_defines_the_kind_unique_and_sign_constraints():
    table = CreditLedger.__table__
    names = {constraint.name for constraint in table.constraints}
    kind_check = next(c for c in table.constraints if c.name == "chk_credit_ledger_kind")
    sign_check = next(c for c in table.constraints if c.name == "chk_credit_ledger_amount_sign")
    assert isinstance(kind_check, CheckConstraint)
    assert isinstance(sign_check, CheckConstraint)
    assert "reversal" in str(kind_check.sqltext)
    assert "reversal" in str(sign_check.sqltext)
    assert "amount <= 0" in str(sign_check.sqltext)
    assert "chk_credit_ledger_amount_sign" in names
    assert any(isinstance(c, UniqueConstraint) and c.name == "uq_credit_ledger_kind_ref" for c in table.constraints)
    assert "idx_credit_ledger_user_id_desc" in {index.name for index in table.indexes}
