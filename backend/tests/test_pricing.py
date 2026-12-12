"""Credit pricing and the startup price table.

The final charge always rounds up and uses Decimal throughout; a fractional
unit is never free and a float never enters the calculation.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

import services.pricing as pricing
from core import settings


@pytest.fixture(autouse=True)
def known_prices(monkeypatch):
    monkeypatch.setattr(
        pricing.settings,
        "MODEL_PRICES",
        {
            "test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"},
            "free/model": {"input_per_mtok_usd": "0", "output_per_mtok_usd": "0"},
        },
    )
    monkeypatch.setattr(pricing.settings, "MARKUP", Decimal("1"))
    monkeypatch.setattr(pricing.settings, "CREDIT_UNITS_PER_USD", 1000)
    monkeypatch.setattr(pricing.settings, "WEB_SEARCH_CREDIT_UNITS", 1000)


def test_cost_is_the_sum_of_input_and_output_rounded_up():
    # 1M input at $1 plus 1M output at $2 = $3 = 3_000 units.
    assert pricing.llm_cost_units("test/llm", 1_000_000, 1_000_000) == 3_000


def test_a_fraction_of_a_unit_rounds_up_to_one():
    assert pricing.llm_cost_units("test/llm", 1, 0) == 1


def test_zero_tokens_cost_zero_units():
    assert pricing.llm_cost_units("test/llm", 0, 0) == 0


def test_markup_is_applied_before_rounding(monkeypatch):
    monkeypatch.setattr(pricing.settings, "MARKUP", Decimal("1.5"))
    # $1 input + $2 output = $3, times 1.5 = $4.50 = 4_500 units.
    assert pricing.llm_cost_units("test/llm", 1_000_000, 1_000_000) == 4_500


def test_a_free_model_costs_zero():
    assert pricing.llm_cost_units("free/model", 10_000, 10_000) == 0


def test_an_unknown_model_raises_instead_of_billing_zero():
    with pytest.raises(ValueError, match="MODEL_PRICES"):
        pricing.llm_cost_units("missing/model", 1, 1)


def test_negative_token_counts_are_rejected():
    with pytest.raises(ValueError):
        pricing.llm_cost_units("test/llm", -1, 0)


def test_flat_web_search_charge_comes_from_settings():
    assert pricing.flat_cost_units("web_search") == 1000


def test_an_unknown_flat_charge_raises():
    with pytest.raises(ValueError, match="flat credit price"):
        pricing.flat_cost_units("does_not_exist")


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
