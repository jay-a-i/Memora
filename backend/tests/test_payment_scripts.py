"""Unit tests for payment reconciliation, pack margin and systemd units."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

import scripts.pack_margin as pack_margin
import scripts.reconcile_payments as reconcile
from core import settings
from core.config import BACKEND_DIR, CreditPack
from db import PaymentOrder
from services.payments.types import (
    PaymentProviderError,
    ProviderPayment,
)
from tests.support import FakeDB, FakeResult


def _order(**overrides) -> PaymentOrder:
    data = {
        "id": uuid.uuid4(),
        "user_id": uuid.uuid4(),
        "provider": "razorpay",
        "provider_order_id": f"order_{uuid.uuid4().hex[:8]}",
        "pack_id": "starter",
        "amount_paise": 50_000,
        "currency": "INR",
        "credit_units": 50_000,
        "status": "created",
        "meta_": {"pack_name": "Starter pack"},
    }
    data.update(overrides)
    order = PaymentOrder(**data)
    order.created_at = overrides.get("created_at", datetime.now(UTC))
    order.updated_at = order.created_at
    return order


class ReconcileProvider:
    provider_name = "razorpay"

    def __init__(self, payments_by_order: dict[str, list[ProviderPayment]]) -> None:
        self.payments_by_order = payments_by_order
        self.calls: list[str] = []
        self.errors: dict[str, Exception] = {}

    async def fetch_order_payments(self, provider_order_id: str):
        self.calls.append(provider_order_id)
        if provider_order_id in self.errors:
            raise self.errors[provider_order_id]
        return self.payments_by_order.get(provider_order_id, [])


def _capture(order: PaymentOrder, payment_id: str = "pay_1") -> ProviderPayment:
    return ProviderPayment(
        provider_payment_id=payment_id,
        provider_order_id=order.provider_order_id,
        amount_paise=order.amount_paise,
        currency=order.currency,
        status="captured",
    )


async def test_reconcile_fulfils_only_matching_captured_orders(monkeypatch):
    good = _order(provider_order_id="order_good")
    placeholder = _order(provider_order_id=f"{reconcile.PENDING_PROVIDER_ORDER_PREFIX}abc")
    other_provider = _order(provider="other", provider_order_id="order_other")
    unpaid = _order(provider_order_id="order_unpaid")
    refused = _order(provider_order_id="order_refused")
    errored = _order(provider_order_id="order_error")
    authorized_only = _order(provider_order_id="order_authorized")

    db = FakeDB(
        lambda stmt: FakeResult(
            [good, placeholder, other_provider, unpaid, refused, errored, authorized_only]
        )
    )
    provider = ReconcileProvider(
        {
            "order_good": [_capture(good)],
            "order_refused": [_capture(refused, "pay_refused")],
            "order_authorized": [
                ProviderPayment(
                    provider_payment_id="pay_auth",
                    provider_order_id="order_authorized",
                    amount_paise=50_000,
                    currency="INR",
                    status="authorized",
                )
            ],
        }
    )
    provider.errors["order_error"] = PaymentProviderError("provider down")

    fulfil_calls: list[tuple] = []

    async def fake_fulfil(db, order_id, payment_id, amount, currency):
        fulfil_calls.append((order_id, payment_id, amount, currency))
        if order_id == refused.id:
            raise reconcile.OrderMismatchError("Payment amount or currency does not match")

    monkeypatch.setattr(reconcile, "fulfil_order", fake_fulfil)

    summary = await reconcile.reconcile_open_orders(
        db, provider, min_age_minutes=10, now=datetime.now(UTC)
    )

    assert summary == {
        "scanned": 7,
        "fulfilled": 1,
        "no_payment": 2,
        "refused": 1,
        "skipped_placeholder": 1,
        "skipped_provider": 1,
        "errors": 1,
    }
    assert fulfil_calls == [
        (good.id, "pay_1", 50_000, "INR"),
        (refused.id, "pay_refused", 50_000, "INR"),
    ]
    assert [call for call in provider.calls] == [
        "order_good",
        "order_unpaid",
        "order_refused",
        "order_error",
        "order_authorized",
    ]


async def test_reconcile_query_targets_old_young_open_orders():
    db = FakeDB(lambda stmt: FakeResult([]))
    provider = ReconcileProvider({})

    summary = await reconcile.reconcile_open_orders(
        db, provider, min_age_minutes=15, now=datetime(2026, 12, 17, 12, 0, tzinfo=UTC)
    )

    assert summary["scanned"] == 0
    assert len(db.statements) == 1
    sql = str(db.statements[0]).lower()
    assert "payment_orders" in sql
    assert "status" in sql
    assert "created_at" in sql
    assert db.statements[0].compile().params  # window parameters are bound


async def test_reconcile_rejects_negative_min_age():
    db = FakeDB(lambda stmt: FakeResult([]))
    with pytest.raises(ValueError, match="negative"):
        await reconcile.reconcile_open_orders(db, ReconcileProvider({}), min_age_minutes=-1)


async def test_reconcile_rejects_capture_with_mismatched_amount_or_currency(monkeypatch):
    order = _order(provider_order_id="order_x")
    db = FakeDB(lambda stmt: FakeResult([order]))
    provider = ReconcileProvider(
        {
            "order_x": [
                ProviderPayment(
                    provider_payment_id="pay_wrong_amount",
                    provider_order_id="order_x",
                    amount_paise=49_999,
                    currency="INR",
                    status="captured",
                ),
                ProviderPayment(
                    provider_payment_id="pay_wrong_currency",
                    provider_order_id="order_x",
                    amount_paise=50_000,
                    currency="USD",
                    status="captured",
                ),
                ProviderPayment(
                    provider_payment_id="pay_wrong_order",
                    provider_order_id="order_other",
                    amount_paise=50_000,
                    currency="INR",
                    status="captured",
                ),
            ]
        }
    )
    fulfil = AsyncMock()
    monkeypatch.setattr(reconcile, "fulfil_order", fulfil)

    summary = await reconcile.reconcile_open_orders(db, provider)

    assert summary["no_payment"] == 1
    assert summary["fulfilled"] == 0
    fulfil.assert_not_awaited()


def test_reconcile_main_is_a_noop_when_payments_are_disabled(monkeypatch, capsys):
    monkeypatch.setattr(settings, "PAYMENTS_ENABLED", False)

    def fail_build():
        raise AssertionError("provider must not be built when payments are disabled")

    monkeypatch.setattr(reconcile, "build_payment_provider", fail_build)

    assert reconcile.main([]) == 0
    captured = capsys.readouterr()
    assert "disabled" in captured.out.lower()


def test_reconcile_main_rejects_negative_age(capsys):
    assert reconcile.main(["--min-age-minutes", "-1"]) == 2
    assert "negative" in capsys.readouterr().err.lower()


def test_reconcile_summary_is_readable():
    text = reconcile.format_summary(
        {
            "scanned": 3,
            "fulfilled": 1,
            "no_payment": 1,
            "refused": 0,
            "skipped_placeholder": 0,
            "skipped_provider": 0,
            "errors": 1,
        }
    )
    assert "3 scanned" in text
    assert "1 fulfilled" in text
    assert "1 error(s)" in text


# ---------------------------------------------------------------------------
# pack_margin.py
# ---------------------------------------------------------------------------


def _pack(**overrides) -> CreditPack:
    data = {
        "id": "starter",
        "name": "Starter",
        "price_paise": 10_000,
        "credits": 100,
    }
    data.update(overrides)
    return CreditPack(**data)


def test_pack_margin_calculates_provider_cost_markup_fee_and_margin():
    [item] = pack_margin.calculate_pack_margins(
        [_pack(price_paise=10_000, credits=100)],
        markup=Decimal("2.0"),
        credit_units_per_credit=10_000,
        credit_units_per_usd=1_000_000,
        usd_inr=Decimal("88"),
        gateway_fee_percent=Decimal("2.36"),
        model_prices={
            "test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"}
        },
        llm="test/llm",
    )

    assert item.price_inr == Decimal("100")
    # 100 credits * 10000 units = 1,000,000 units; at MARKUP=2 that covers
    # $0.50 of provider spend = INR 44 at 88 INR/USD.
    assert item.provider_cost_inr == Decimal("44")
    assert item.gateway_fee_inr == Decimal("2.36")
    assert item.margin_inr == Decimal("53.64")
    assert item.margin_percent == Decimal("53.64")
    assert item.below_break_even is False
    assert item.reference_input_tokens == Decimal("500000")


def test_pack_margin_detects_break_even_and_negative_margin():
    packs = [
        _pack(id="ok", name="OK", price_paise=10_000, credits=100),
        _pack(id="thin", name="Thin", price_paise=1_000, credits=10),
    ]
    [below] = pack_margin.calculate_pack_margins(
        [packs[1]],
        markup=Decimal("1"),
        credit_units_per_credit=10_000,
        credit_units_per_usd=1_000_000,
        usd_inr=Decimal("100"),
        gateway_fee_percent=Decimal("0"),
    )
    # 10 credits = 100,000 units = $0.10 = INR 10 at 100 INR/USD = the ₹10 price.
    assert below.margin_inr == Decimal("0")
    assert below.below_break_even is False

    [loss] = pack_margin.calculate_pack_margins(
        [packs[1]],
        markup=Decimal("1"),
        credit_units_per_credit=10_000,
        credit_units_per_usd=1_000_000,
        usd_inr=Decimal("120"),
        gateway_fee_percent=Decimal("2.36"),
    )
    assert loss.margin_inr < 0
    assert loss.below_break_even is True


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"markup": "0"}, "MARKUP"),
        ({"usd_inr": "0"}, "--usd-inr"),
        ({"gateway_fee_percent": "-1"}, "--gateway-fee-percent"),
        ({"credit_units_per_credit": 0}, "unit scales"),
        ({"credit_units_per_usd": 0}, "unit scales"),
    ],
)
def test_pack_margin_rejects_invalid_inputs(kwargs, message):
    base = {
        "markup": Decimal("1"),
        "credit_units_per_credit": 10_000,
        "credit_units_per_usd": 1_000_000,
        "usd_inr": Decimal("88"),
        "gateway_fee_percent": Decimal("2.36"),
    }
    base.update(kwargs)
    with pytest.raises(ValueError, match=message):
        pack_margin.calculate_pack_margins([_pack()], **base)


def test_pack_margin_script_prints_report_and_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(
        settings, "CREDIT_PACKS", [_pack(price_paise=10_000, credits=100)]
    )
    monkeypatch.setattr(settings, "MARKUP", Decimal("2.0"))
    monkeypatch.setattr(settings, "CREDIT_UNITS_PER_CREDIT", 10_000)
    monkeypatch.setattr(settings, "CREDIT_UNITS_PER_USD", 1_000_000)
    monkeypatch.setattr(settings, "LLM", "test/llm")
    monkeypatch.setattr(
        settings,
        "MODEL_PRICES",
        {"test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"}},
    )

    assert pack_margin.main(["--usd-inr", "88"]) == 0
    first = capsys.readouterr().out
    assert "starter" in first
    assert "price ₹100.00" in first
    assert "provider cost ₹44.00" in first
    assert "gateway fee ₹2.36" in first
    assert "margin ₹53.64" in first
    assert "2.36% is an assumption" in first

    assert (
        pack_margin.main(
            ["--usd-inr", "88", "--gateway-fee-percent", "60"]
        )
        == 1
    )
    second = capsys.readouterr().out
    assert "BELOW BREAK-EVEN" in second


def test_pack_margin_default_gateway_fee_is_labelled_assumption(capsys):
    assert pack_margin.DEFAULT_GATEWAY_FEE_PERCENT == Decimal("2.36")
    assert "assumption" in pack_margin.GATEWAY_FEE_ASSUMPTION.lower()
    with pytest.raises(SystemExit) as raised:
        pack_margin._parser().parse_args([])
    assert raised.value.code == 2
    capsys.readouterr()


def test_pack_margin_empty_packs_is_not_an_error(monkeypatch, capsys):
    monkeypatch.setattr(settings, "CREDIT_PACKS", [])
    assert pack_margin.main(["--usd-inr", "88"]) == 0
    assert "empty" in capsys.readouterr().out.lower()


# ---------------------------------------------------------------------------
# systemd units and deploy helper
# ---------------------------------------------------------------------------

REPO_ROOT = BACKEND_DIR.parent
SYSTEMD_DIR = REPO_ROOT / "deploy" / "systemd"


def test_reconcile_systemd_units_are_hourly_and_modelled_on_backup():
    service = (SYSTEMD_DIR / "app-reconcile.service").read_text(encoding="utf-8")
    timer = (SYSTEMD_DIR / "app-reconcile.timer").read_text(encoding="utf-8")
    backup_service = (SYSTEMD_DIR / "app-backup.service").read_text(encoding="utf-8")

    assert "Type=oneshot" in service
    assert "ExecStart=/opt/memora/deploy/reconcile.sh" in service
    assert "User=deploy" in service
    assert "After=docker.service" in service
    assert "Requires=docker.service" in service
    assert "Type=oneshot" in backup_service
    assert "User=deploy" in backup_service

    assert "OnCalendar=hourly" in timer
    assert "Unit=app-reconcile.service" in timer
    assert "Persistent=true" in timer
    assert "WantedBy=timers.target" in timer

    script = (REPO_ROOT / "deploy" / "reconcile.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in script
    assert "python scripts/reconcile_payments.py" in script
    assert "exec -T backend" in script


def test_systemd_timer_has_no_unsafe_shortcut():
    timer = (SYSTEMD_DIR / "app-reconcile.timer").read_text(encoding="utf-8")
    assert "OnCalendar=hourly" in timer
    assert "Persistent=true" in timer
    service = (SYSTEMD_DIR / "app-reconcile.service").read_text(encoding="utf-8")
    assert "reconcile.sh" in service
