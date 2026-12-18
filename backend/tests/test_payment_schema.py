"""Unit checks for the payment tables, model exports and schema snapshot."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import CheckConstraint, UniqueConstraint

from db import PAYMENT_ORDER_STATUSES, PaymentEvent, PaymentOrder

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCHEMA_SQL = BACKEND_DIR / "db" / "schema.sql"


def test_payment_models_are_exported_with_the_documented_columns():
    assert PAYMENT_ORDER_STATUSES == (
        "created",
        "paid",
        "failed",
        "refunded",
        "partially_refunded",
    )
    assert set(PaymentOrder.__table__.columns.keys()) == {
        "id",
        "user_id",
        "provider",
        "provider_order_id",
        "pack_id",
        "amount_paise",
        "currency",
        "credit_units",
        "status",
        "provider_payment_id",
        "refunded_paise",
        "reversal_shortfall_units",
        "created_at",
        "paid_at",
        "updated_at",
        "meta",
    }
    assert PaymentOrder.meta_.name == "meta"
    assert set(PaymentEvent.__table__.columns.keys()) == {
        "provider",
        "event_id",
        "event_type",
        "received_at",
        "processed_at",
    }
    assert [column.name for column in PaymentEvent.__table__.primary_key.columns] == [
        "provider",
        "event_id",
    ]


def test_payment_order_defines_constraints_and_indexes():
    table = PaymentOrder.__table__
    names = {constraint.name for constraint in table.constraints}
    assert any(
        isinstance(c, UniqueConstraint) and c.name == "uq_payment_orders_provider_order"
        for c in table.constraints
    )
    for name in (
        "chk_payment_orders_currency",
        "chk_payment_orders_status",
        "chk_payment_orders_amount_paise",
        "chk_payment_orders_credit_units",
        "chk_payment_orders_refunded_paise",
        "chk_payment_orders_reversal_shortfall",
    ):
        assert name in names
        assert isinstance(
            next(c for c in table.constraints if c.name == name), CheckConstraint
        )

    indexes = {index.name: index for index in table.indexes}
    payment_index = indexes["uq_payment_orders_provider_payment_id"]
    assert payment_index.unique
    assert str(payment_index.dialect_options["postgresql"]["where"]) == (
        "provider_payment_id IS NOT NULL"
    )
    assert "idx_payment_orders_user_created" in indexes


def test_schema_sql_contains_the_payment_objects():
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    for fragment in (
        "CREATE TABLE IF NOT EXISTS payment_orders",
        "CREATE TABLE IF NOT EXISTS payment_events",
        "uq_payment_orders_provider_order",
        "chk_payment_orders_currency",
        "chk_payment_orders_status",
        "chk_payment_orders_amount_paise",
        "chk_payment_orders_credit_units",
        "chk_payment_orders_refunded_paise",
        "chk_payment_orders_reversal_shortfall",
        "uq_payment_orders_provider_payment_id",
        "idx_payment_orders_user_created",
        "pk_payment_events",
        "refunded_paise           BIGINT NOT NULL DEFAULT 0",
        "reversal_shortfall_units BIGINT NOT NULL DEFAULT 0",
    ):
        assert fragment in sql
