"""OpenRouter provider preferences: parsing, startup guards and warnings."""

from __future__ import annotations

import json
import logging
from decimal import Decimal

import pytest
from pydantic import ValidationError

from core.config import Settings

FULL_PREFS = {
    "order": ["OpenAI", "Anthropic"],
    "only": ["OpenAI"],
    "ignore": ["Together"],
    "allow_fallbacks": False,
    "require_parameters": True,
    "data_collection": "deny",
    "zdr": True,
    "quantizations": ["fp8", "int8"],
    "sort": "throughput",
    "max_price": {"prompt": 0.15, "completion": 0.60, "request": 0.001},
}


def _settings(**overrides) -> Settings:
    overrides.setdefault("_env_file", None)
    return Settings(**overrides)


def _prod_kwargs(**overrides):
    base = {
        "APP_ENV": "production",
        "COOKIE_SECURE": True,
        "FRONTEND_URL": "https://example.com",
        "OPENROUTER_API_KEY": "sk-or-real",
        "COHERE_API_KEY": "cohere-real",
        "TAVILY_API_KEY": "tvly-real",
        "SMTP_PASSWORD": "smtp-real",
        "SMTP_SECURITY": "starttls",
        "SMTP_HOST": "smtp.example.com",
        "LLM": "test/llm",
        "EMBEDDING_MODEL": "test/embedding",
        "MODEL_PRICES": {
            "test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"}
        },
    }
    base.update(overrides)
    return base


def test_provider_prefs_default_is_empty(monkeypatch):
    monkeypatch.delenv("OPENROUTER_PROVIDER_PREFS", raising=False)
    assert _settings().OPENROUTER_PROVIDER_PREFS == {}


@pytest.mark.parametrize("value", ["", "   ", None])
def test_empty_values_mean_no_provider_prefs(value):
    assert _settings(OPENROUTER_PROVIDER_PREFS=value).OPENROUTER_PROVIDER_PREFS == {}


def test_valid_provider_prefs_parse_from_json_string():
    prefs = _settings(
        OPENROUTER_PROVIDER_PREFS=json.dumps(FULL_PREFS)
    ).OPENROUTER_PROVIDER_PREFS

    assert prefs == FULL_PREFS
    assert type(prefs["max_price"]["prompt"]) is float
    assert type(prefs["max_price"]["completion"]) is float
    assert not isinstance(prefs["max_price"]["prompt"], Decimal)


def test_valid_provider_prefs_accept_full_dict_and_integral_numbers():
    prefs = {
        "order": ["OpenAI"],
        "only": ["OpenAI"],
        "ignore": [],
        "allow_fallbacks": True,
        "require_parameters": False,
        "data_collection": "allow",
        "zdr": False,
        "quantizations": [],
        "sort": "price",
        "max_price": {"prompt": 0, "completion": 1},
    }

    assert (
        _settings(OPENROUTER_PROVIDER_PREFS=prefs).OPENROUTER_PROVIDER_PREFS
        == prefs
    )


def test_decimal_values_become_json_numbers():
    prefs = _settings(
        OPENROUTER_PROVIDER_PREFS={
            "max_price": {"prompt": Decimal("0.15"), "completion": Decimal("1")}
        }
    ).OPENROUTER_PROVIDER_PREFS

    assert prefs["max_price"] == {"prompt": 0.15, "completion": 1}
    assert type(prefs["max_price"]["prompt"]) is float
    assert type(prefs["max_price"]["completion"]) is int


@pytest.mark.parametrize("raw", ["{not json", '{"max_price":'])
def test_invalid_json_is_rejected(raw):
    with pytest.raises(
        ValidationError, match="OPENROUTER_PROVIDER_PREFS must be a valid JSON object"
    ):
        _settings(OPENROUTER_PROVIDER_PREFS=raw)


@pytest.mark.parametrize("value", ["[]", "[1, 2]", '"deny"', "42", "true"])
def test_non_object_json_is_rejected(value):
    with pytest.raises(ValidationError, match="must be a JSON object"):
        _settings(OPENROUTER_PROVIDER_PREFS=value)


def test_non_object_python_value_is_rejected():
    with pytest.raises(ValidationError, match="must be a JSON object"):
        _settings(OPENROUTER_PROVIDER_PREFS=["max_price"])


def test_unknown_provider_key_is_rejected():
    with pytest.raises(ValidationError) as exc_info:
        _settings(OPENROUTER_PROVIDER_PREFS={"max_tokens": 10})

    message = str(exc_info.value)
    assert "unknown key" in message
    assert "max_tokens" in message


def test_unknown_max_price_key_is_rejected():
    with pytest.raises(ValidationError, match="max_price has unknown key"):
        _settings(
            OPENROUTER_PROVIDER_PREFS={"max_price": {"input": 0.15}}
        )


@pytest.mark.parametrize(
    ("prefs", "expected"),
    [
        ({"allow_fallbacks": "true"}, "allow_fallbacks"),
        ({"allow_fallbacks": 1}, "allow_fallbacks"),
        ({"require_parameters": "false"}, "require_parameters"),
        ({"zdr": 0}, "zdr"),
        ({"order": "OpenAI"}, "order"),
        ({"only": ["OpenAI", 1]}, "only"),
        ({"ignore": [True]}, "ignore"),
        ({"quantizations": "fp8"}, "quantizations"),
        ({"sort": "cheapest"}, "sort"),
        ({"data_collection": "always"}, "data_collection"),
        ({"data_collection": "ALLOW"}, "data_collection"),
        ({"data_collection": 1}, "data_collection"),
        ({"max_price": []}, "max_price"),
        ({"max_price": {"prompt": "0.15"}}, "max_price.prompt"),
        ({"max_price": {"completion": "0.60"}}, "max_price.completion"),
        ({"max_price": {"prompt": True}}, "max_price.prompt"),
        ({"max_price": {"prompt": -0.01}}, "max_price.prompt"),
        ({"max_price": {"completion": -1}}, "max_price.completion"),
        ({"max_price": {"request": -0.001}}, "max_price.request"),
        ({"max_price": {"prompt": float("nan")}}, "max_price.prompt"),
        ({"max_price": {"prompt": float("inf")}}, "max_price.prompt"),
        ({"max_price": {"other": 1}}, "max_price"),
    ],
)
def test_invalid_provider_pref_values_are_rejected(prefs, expected):
    with pytest.raises(ValidationError) as exc_info:
        _settings(OPENROUTER_PROVIDER_PREFS=prefs)

    assert expected in str(exc_info.value)


def test_string_numbers_are_rejected_consistently():
    for price_key in ("prompt", "completion", "request"):
        with pytest.raises(ValidationError) as exc_info:
            _settings(
                OPENROUTER_PROVIDER_PREFS={
                    "max_price": {price_key: "0.15"}
                }
            )
        message = str(exc_info.value)
        assert f"max_price.{price_key}" in message
        assert "number" in message


def test_invalid_json_numeric_literals_are_rejected():
    with pytest.raises(ValidationError):
        _settings(
            OPENROUTER_PROVIDER_PREFS='{"max_price": {"prompt": NaN}}'
        )


def test_max_price_equal_or_lower_than_billed_is_allowed():
    prices = {
        "test/llm": {
            "input_per_mtok_usd": "0.15",
            "output_per_mtok_usd": "0.60",
        }
    }
    for cap in (
        {"prompt": 0.15, "completion": 0.60},
        {"prompt": 0.14, "completion": 0.59},
        {"prompt": 0, "completion": 0},
        {"request": 0.01},
    ):
        settings = _settings(
            MODEL_PRICES=prices,
            OPENROUTER_PROVIDER_PREFS={"max_price": cap},
        )
        assert settings.OPENROUTER_PROVIDER_PREFS["max_price"] == cap


@pytest.mark.parametrize(
    ("cap", "price_key", "billed"),
    [
        ({"prompt": 1.01}, "prompt", "1"),
        ({"completion": 2.01}, "completion", "2"),
        ({"prompt": 0.5, "completion": 2.01}, "completion", "2"),
    ],
)
def test_max_price_above_billed_refuses_startup_and_names_both_values(
    cap, price_key, billed
):
    with pytest.raises(ValidationError) as exc_info:
        _settings(OPENROUTER_PROVIDER_PREFS={"max_price": cap})

    message = str(exc_info.value)
    assert f"max_price.{price_key}" in message
    assert f"({cap[price_key]})" in message
    assert f"({billed})" in message


def test_max_price_is_compared_with_the_configured_llm_price():
    prices = {
        "test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"},
        "other/model": {
            "input_per_mtok_usd": "10",
            "output_per_mtok_usd": "20",
        },
    }
    # 5 exceeds test/llm's price but not the configured LLM's price.
    settings = _settings(
        LLM="other/model",
        MODEL_PRICES=prices,
        OPENROUTER_PROVIDER_PREFS={"max_price": {"prompt": 5}},
    )
    assert settings.OPENROUTER_PROVIDER_PREFS["max_price"] == {"prompt": 5}

    with pytest.raises(ValidationError, match="other/model"):
        _settings(
            LLM="other/model",
            MODEL_PRICES=prices,
            OPENROUTER_PROVIDER_PREFS={"max_price": {"prompt": 11}},
        )


def _uncapped_warnings(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if "uncapped" in record.getMessage().lower()
    ]


def test_production_warns_when_max_price_is_missing_and_zero_prices_disallowed(
    caplog,
):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        settings = _settings(**_prod_kwargs())

    assert settings.APP_ENV == "production"
    warnings = _uncapped_warnings(caplog)
    assert warnings
    assert "max_price" in warnings[0]


def test_production_does_not_warn_when_max_price_is_set(caplog):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        settings = _settings(
            **_prod_kwargs(
                OPENROUTER_PROVIDER_PREFS={
                    "max_price": {"prompt": 0.5, "completion": 1.0}
                }
            )
        )

    assert settings.APP_ENV == "production"
    assert _uncapped_warnings(caplog) == []


def test_production_does_not_warn_when_zero_prices_are_explicitly_allowed(caplog):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        settings = _settings(**_prod_kwargs(ALLOW_ZERO_PRICES=True))

    assert settings.APP_ENV == "production"
    assert _uncapped_warnings(caplog) == []


def test_development_does_not_emit_the_production_uncapped_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        settings = _settings(APP_ENV="development")

    assert settings.APP_ENV == "development"
    assert _uncapped_warnings(caplog) == []
