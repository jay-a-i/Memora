"""Credit pricing and the startup price table.

The final charge always rounds up and uses Decimal throughout; a fractional
unit is never free and a float never enters the calculation.
"""

from __future__ import annotations

import logging
from decimal import Decimal

import pytest

import services.pricing as pricing
from core import settings
from services.metering import UsageMeter


@pytest.fixture(autouse=True)
def known_prices(monkeypatch):
    monkeypatch.setattr(
        pricing.settings,
        "MODEL_PRICES",
        {
            "test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"},
            "cheap/model": {
                "input_per_mtok_usd": "0.4",
                "output_per_mtok_usd": "0.4",
            },
            "free/model": {"input_per_mtok_usd": "0", "output_per_mtok_usd": "0"},
        },
    )
    monkeypatch.setattr(pricing.settings, "MARKUP", Decimal("1"))
    monkeypatch.setattr(pricing.settings, "CREDIT_UNITS_PER_USD", 1_000_000)
    monkeypatch.setattr(pricing.settings, "WEB_SEARCH_CREDIT_UNITS", 10_000)


def test_cost_is_the_sum_of_input_and_output_rounded_up():
    # 1M input at $1 plus 1M output at $2 = $3 = 3_000_000 units.
    assert pricing.llm_cost_units("test/llm", 1_000_000, 1_000_000) == 3_000_000


def test_a_sub_unit_cost_rounds_up_to_one_and_overcharges_by_less_than_a_unit():
    # 1 input token at $0.40/M = $0.0000004 = 0.4 units.
    units = pricing.llm_cost_units("cheap/model", 1, 0)

    assert units == 1
    assert Decimal(units) - Decimal("0.4") <= 1


def test_the_0_00012_usd_example_is_120_units():
    # 120 input tokens at $1/M = $0.00012.
    units = pricing.llm_cost_units("test/llm", 120, 0)
    exact = Decimal("0.00012") * pricing.settings.CREDIT_UNITS_PER_USD

    assert units == 120
    assert abs(Decimal(units) - exact) <= 1


def test_the_0_00063_usd_example_is_630_units():
    # 315 output tokens at $2/M = $0.00063.
    units = pricing.llm_cost_units("test/llm", 0, 315)
    exact = Decimal("0.00063") * pricing.settings.CREDIT_UNITS_PER_USD

    assert units == 630
    assert abs(Decimal(units) - exact) <= 1


def test_a_multi_call_turn_is_within_one_unit_of_the_exact_total():
    meter = UsageMeter()
    meter.add_llm(
        model="test/llm",
        input_tokens=120,
        output_tokens=0,
        units=pricing.llm_cost_units("test/llm", 120, 0),
    )
    meter.add_llm(
        model="test/llm",
        input_tokens=0,
        output_tokens=315,
        units=pricing.llm_cost_units("test/llm", 0, 315),
    )
    exact = (Decimal("0.00012") + Decimal("0.00063")) * 1_000_000

    assert meter.total_units == 750
    assert abs(Decimal(meter.total_units) - exact) <= 1


def test_zero_tokens_cost_zero_units():
    assert pricing.llm_cost_units("test/llm", 0, 0) == 0


def test_markup_is_applied_before_rounding(monkeypatch):
    monkeypatch.setattr(pricing.settings, "MARKUP", Decimal("1.5"))
    # $1 input + $2 output = $3, times 1.5 = $4.50 = 4_500_000 units.
    assert pricing.llm_cost_units("test/llm", 1_000_000, 1_000_000) == 4_500_000


def test_a_free_model_costs_zero():
    assert pricing.llm_cost_units("free/model", 10_000, 10_000) == 0


def test_an_unknown_model_raises_instead_of_billing_zero():
    with pytest.raises(ValueError, match="MODEL_PRICES"):
        pricing.llm_cost_units("missing/model", 1, 1)


def test_negative_token_counts_are_rejected():
    with pytest.raises(ValueError):
        pricing.llm_cost_units("test/llm", -1, 0)


def test_flat_web_search_charge_comes_from_settings():
    assert pricing.flat_cost_units("web_search") == 10_000


def test_an_unknown_flat_charge_raises():
    with pytest.raises(ValueError, match="flat credit price"):
        pricing.flat_cost_units("does_not_exist")


def test_default_credit_scale_is_internally_consistent():
    from core.config import Settings

    fields = Settings.model_fields
    units_per_usd = fields["CREDIT_UNITS_PER_USD"].default

    assert units_per_usd == 1_000_000
    # One user-facing credit and one web search are each about one cent.
    assert fields["CREDIT_UNITS_PER_CREDIT"].default == units_per_usd // 100
    assert fields["WEB_SEARCH_CREDIT_UNITS"].default == units_per_usd // 100
    # The turn cap is about $0.25 and the start threshold about $0.02.
    assert fields["MAX_TURN_CREDIT_UNITS"].default == units_per_usd // 4
    assert fields["MIN_CREDIT_UNITS_TO_START"].default == units_per_usd // 50


def test_markup_below_one_warns_but_does_not_fail(caplog):
    from core.config import Settings

    with caplog.at_level(logging.WARNING, logger="core.config"):
        configured = Settings(MARKUP=Decimal("0.5"))

    assert configured.MARKUP == Decimal("0.5")
    assert "MARKUP=0.5" in caplog.text
    assert "below 1.0" in caplog.text


def test_the_worst_case_one_call_and_turn_are_upper_bounds(monkeypatch):
    monkeypatch.setattr(pricing.settings, "MAX_CONTEXT_TOKENS", 1000)
    monkeypatch.setattr(pricing.settings, "MAX_OUTPUT_TOKENS_PER_CALL", 100)

    # (1000 * $1 + 100 * $2) / 1M * 1M units/USD = 1_200 units per call.
    assert pricing.worst_case_call_units("test/llm") == 1_200
    assert pricing.worst_case_turn_units("test/llm", 30) == 36_000


def test_the_worst_case_turn_requires_at_least_one_call():
    with pytest.raises(ValueError, match="recursion_limit"):
        pricing.worst_case_turn_units("test/llm", 0)


def test_settings_reject_an_output_cap_below_64():
    from pydantic import ValidationError

    from core.config import Settings

    with pytest.raises(ValidationError):
        Settings(MAX_OUTPUT_TOKENS_PER_CALL=63)


def test_settings_accept_the_minimum_output_cap():
    from core.config import Settings

    assert Settings(MAX_OUTPUT_TOKENS_PER_CALL=64).MAX_OUTPUT_TOKENS_PER_CALL == 64


def test_the_configured_llm_has_a_price():
    """The test environment must exercise the startup validation path."""
    assert settings.LLM in settings.MODEL_PRICES


def test_settings_reject_a_model_without_a_price():
    from pydantic import ValidationError

    from core.config import Settings

    with pytest.raises(ValidationError, match="MODEL_PRICES"):
        Settings(LLM="unknown/model")


def test_settings_reject_a_non_decimal_price():
    from pydantic import ValidationError

    from core.config import Settings

    with pytest.raises(ValidationError, match="decimal string"):
        Settings(
            MODEL_PRICES={
                "test/llm": {
                    "input_per_mtok_usd": "not-a-number",
                    "output_per_mtok_usd": "1",
                }
            }
        )
