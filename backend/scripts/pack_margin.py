"""Show the margin of each configured credit pack.

Run from ``backend/`` with the real ``app.env`` loaded:

    python scripts/pack_margin.py --usd-inr 88

For every pack in ``CREDIT_PACKS`` this prints:

* the customer price in INR (from integer paise),
* the provider cost of consuming all of the pack's credits at the current
  ``MARKUP`` (using ``CREDIT_UNITS_PER_USD`` and ``CREDIT_UNITS_PER_CREDIT``),
* the estimated payment-gateway fee, and
* the remaining margin in INR and as a percentage of the price.

``MARKUP`` scales raw provider cost into credit units
(``units = provider_usd * MARKUP * CREDIT_UNITS_PER_USD``), so the provider
cost capacity represented by a pack is
``pack_units / (MARKUP * CREDIT_UNITS_PER_USD)`` US dollars. The configured
``MODEL_PRICES`` are shown as a token-equivalent reference for the configured
``LLM``; they do not change that total-cost calculation.

This script only reports numbers. It never picks or suggests prices for you.
It exits non-zero if any pack is below break-even.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from core.config import CreditPack, settings  # noqa: E402

# Roughly the Indian card gateway rate (about 2%) plus 18% GST on the fee:
# 2% * 1.18 = 2.36%. This is an assumption and may differ per account/card.
DEFAULT_GATEWAY_FEE_PERCENT = Decimal("2.36")
GATEWAY_FEE_ASSUMPTION = (
    "2.36% is an assumption (~2% gateway fee + 18% GST on the fee); "
    "check your actual Razorpay rate"
)


@dataclass(frozen=True)
class PackMargin:
    pack: CreditPack
    price_inr: Decimal
    provider_cost_inr: Decimal
    gateway_fee_inr: Decimal
    margin_inr: Decimal
    margin_percent: Decimal
    reference_input_tokens: Decimal | None

    @property
    def below_break_even(self) -> bool:
        return self.margin_inr < 0


def _decimal(value) -> Decimal:
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _reference_input_tokens(
    provider_cost_usd: Decimal,
    *,
    model_prices: dict[str, dict[str, str]] | None,
    llm: str | None,
) -> Decimal | None:
    """Equivalent input tokens at the configured LLM price, if one is set."""
    if not model_prices:
        return None
    prices = model_prices.get(llm) if llm else None
    if prices is None:
        prices = next(iter(model_prices.values()), None)
    if not prices:
        return None
    try:
        input_price = Decimal(str(prices.get("input_per_mtok_usd", "0")))
    except Exception:
        return None
    if input_price <= 0:
        return None
    return provider_cost_usd * Decimal(1_000_000) / input_price


def calculate_pack_margins(
    packs: list[CreditPack],
    *,
    markup: Decimal | str | float,
    credit_units_per_credit: int,
    credit_units_per_usd: int,
    usd_inr: Decimal | str | float,
    gateway_fee_percent: Decimal | str | float = DEFAULT_GATEWAY_FEE_PERCENT,
    model_prices: dict[str, dict[str, str]] | None = None,
    llm: str | None = None,
) -> list[PackMargin]:
    markup_d = _decimal(markup)
    usd_inr_d = _decimal(usd_inr)
    fee_percent_d = _decimal(gateway_fee_percent)
    if markup_d <= 0:
        raise ValueError("MARKUP must be positive.")
    if usd_inr_d <= 0:
        raise ValueError("--usd-inr must be positive.")
    if fee_percent_d < 0:
        raise ValueError("--gateway-fee-percent cannot be negative.")
    if credit_units_per_credit <= 0 or credit_units_per_usd <= 0:
        raise ValueError("credit unit scales must be positive.")

    unit_scale = Decimal(credit_units_per_credit)
    units_per_usd = Decimal(credit_units_per_usd)
    results: list[PackMargin] = []
    for pack in packs:
        price_inr = Decimal(int(pack.price_paise)) / Decimal(100)
        pack_units = Decimal(int(pack.credits)) * unit_scale
        provider_cost_usd = pack_units / (units_per_usd * markup_d)
        provider_cost_inr = provider_cost_usd * usd_inr_d
        gateway_fee_inr = price_inr * fee_percent_d / Decimal(100)
        margin_inr = price_inr - provider_cost_inr - gateway_fee_inr
        margin_percent = (
            margin_inr / price_inr * Decimal(100) if price_inr > 0 else Decimal(0)
        )
        results.append(
            PackMargin(
                pack=pack,
                price_inr=price_inr,
                provider_cost_inr=provider_cost_inr,
                gateway_fee_inr=gateway_fee_inr,
                margin_inr=margin_inr,
                margin_percent=margin_percent,
                reference_input_tokens=_reference_input_tokens(
                    provider_cost_usd, model_prices=model_prices, llm=llm
                ),
            )
        )
    return results


def _money(value: Decimal) -> str:
    return f"₹{value.quantize(Decimal('0.01'))}"


def format_report(
    margins: list[PackMargin],
    *,
    usd_inr: Decimal,
    gateway_fee_percent: Decimal,
    markup: Decimal,
    llm: str | None,
) -> list[str]:
    lines = [
        (
            f"Assumptions: USD/INR={usd_inr}, gateway fee={gateway_fee_percent}% "
            f"({GATEWAY_FEE_ASSUMPTION}), MARKUP={markup}"
            + (f", reference LLM={llm}" if llm else "")
        )
    ]
    if not margins:
        lines.append("No credit packs configured (CREDIT_PACKS is empty).")
        return lines
    for item in margins:
        status = "BELOW BREAK-EVEN" if item.below_break_even else "ok"
        line = (
            f"{item.pack.id} ({item.pack.name}, {item.pack.credits} credits): "
            f"price {_money(item.price_inr)} | "
            f"provider cost {_money(item.provider_cost_inr)} | "
            f"gateway fee {_money(item.gateway_fee_inr)} | "
            f"margin {_money(item.margin_inr)} "
            f"({item.margin_percent.quantize(Decimal('0.1'))}%) "
            f"[{status}]"
        )
        if item.reference_input_tokens is not None:
            line += (
                " | provider cost equals ~"
                f"{item.reference_input_tokens.quantize(Decimal('1'))} "
                "input tokens at the configured LLM price"
            )
        lines.append(line)
    return lines


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Report per-pack credit provider cost and margin (never sets prices)."
    )
    parser.add_argument(
        "--usd-inr",
        type=Decimal,
        required=True,
        help="Exchange rate: INR per 1 USD (required; no rate is guessed).",
    )
    parser.add_argument(
        "--gateway-fee-percent",
        type=Decimal,
        default=DEFAULT_GATEWAY_FEE_PERCENT,
        help=(
            "Payment gateway fee as a percent of the price "
            f"(default {DEFAULT_GATEWAY_FEE_PERCENT}; "
            f"{GATEWAY_FEE_ASSUMPTION})."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    markup = _decimal(settings.MARKUP)
    try:
        margins = calculate_pack_margins(
            list(settings.CREDIT_PACKS),
            markup=markup,
            credit_units_per_credit=int(settings.CREDIT_UNITS_PER_CREDIT),
            credit_units_per_usd=int(settings.CREDIT_UNITS_PER_USD),
            usd_inr=args.usd_inr,
            gateway_fee_percent=args.gateway_fee_percent,
            model_prices=settings.MODEL_PRICES,
            llm=settings.LLM,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    for line in format_report(
        margins,
        usd_inr=args.usd_inr,
        gateway_fee_percent=args.gateway_fee_percent,
        markup=markup,
        llm=settings.LLM,
    ):
        print(line)
    return 1 if any(item.below_break_even for item in margins) else 0


if __name__ == "__main__":
    raise SystemExit(main())
