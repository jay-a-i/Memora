"""Pure conversions from usage to integer credit units.

Stored amounts are integers; every intermediate value here is a ``Decimal``.
The final charge is rounded up, so a turn that consumes a fraction of a unit
is never free. Prices come from ``settings.MODEL_PRICES`` and are validated at
startup by ``core.config``.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal

from core import settings

_UNITS_PER_MTOK = Decimal(1_000_000)


def _model_prices(model: str) -> tuple[Decimal, Decimal]:
    prices = settings.MODEL_PRICES.get(model)
    if prices is None:
        # Startup validation makes this unreachable for the configured model,
        # but a caller may pass another id; fail loudly instead of billing zero.
        raise ValueError(f"No MODEL_PRICES entry for model {model!r}")
    return Decimal(prices["input_per_mtok_usd"]), Decimal(prices["output_per_mtok_usd"])


def llm_cost_units(model: str, input_tokens: int, output_tokens: int) -> int:
    """Return the integer units charged for one model call, rounded up."""
    if input_tokens < 0 or output_tokens < 0:
        raise ValueError("token counts cannot be negative")

    input_price, output_price = _model_prices(model)
    usd = (
        Decimal(input_tokens) * input_price + Decimal(output_tokens) * output_price
    ) / _UNITS_PER_MTOK
    units = usd * settings.MARKUP * Decimal(settings.CREDIT_UNITS_PER_USD)
    return int(units.to_integral_value(rounding=ROUND_CEILING))


def worst_case_call_units(model: str) -> int:
    """Upper bound for one model call: full context in, full output cap out."""
    return llm_cost_units(
        model,
        settings.MAX_CONTEXT_TOKENS,
        settings.MAX_OUTPUT_TOKENS_PER_CALL,
    )


def worst_case_turn_units(model: str, recursion_limit: int) -> int:
    """Upper bound for one graph run: every allowed step is a full call."""
    if recursion_limit < 1:
        raise ValueError("recursion_limit must be at least 1")

    return worst_case_call_units(model) * recursion_limit


def embedding_cost_units(chunk_texts) -> tuple[int, int]:
    """Estimate ingestion embedding cost for ``chunk_texts``.

    Returns ``(estimated_tokens, units)`` where the token estimate is
    ``ceil(total_chars / 4)`` and the unit charge prices that estimate at
    ``EMBEDDING_PRICE_PER_MTOK_USD`` with the usual markup and unit scale,
    rounded up. Pure decimal arithmetic, matching ``llm_cost_units``.
    """
    total_chars = sum(len(text) for text in chunk_texts)
    tokens = Decimal(total_chars) / Decimal(4)
    usd = tokens * settings.EMBEDDING_PRICE_PER_MTOK_USD / _UNITS_PER_MTOK
    units = usd * settings.MARKUP * Decimal(settings.CREDIT_UNITS_PER_USD)
    return (
        int(tokens.to_integral_value(rounding=ROUND_CEILING)),
        int(units.to_integral_value(rounding=ROUND_CEILING)),
    )


def flat_cost_units(name: str) -> int:
    """Return the integer units charged for one non-token tool call."""
    if name == "web_search":
        return settings.WEB_SEARCH_CREDIT_UNITS
    raise ValueError(f"No flat credit price for {name!r}")
