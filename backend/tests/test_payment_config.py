"""Hermetic tests for payment settings and their guard rails."""

from __future__ import annotations

import json
import logging

import pytest
from dotenv import dotenv_values

from core.config import BACKEND_DIR, CreditPack, Settings

REPO_ROOT = BACKEND_DIR.parent
APP_ENV_EXAMPLE = BACKEND_DIR / "app.env.example"
PROD_ENV_EXAMPLE = REPO_ROOT / "deploy" / ".env.production.example"
COMPOSE = REPO_ROOT / "deploy" / "docker-compose.prod.yml"

PACK = {
    "id": "starter",
    "name": "Starter",
    "price_paise": 10_000,
    "credits": 100,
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


def _enabled_kwargs(**overrides):
    base = {
        "PAYMENTS_ENABLED": True,
        "RAZORPAY_KEY_ID": "rzp_test_fakekeyid",
        "RAZORPAY_KEY_SECRET": "test-key-secret",
        "RAZORPAY_WEBHOOK_SECRET": "test-webhook-secret",
        "CREDIT_PACKS": [PACK],
    }
    base.update(overrides)
    return base


def test_payment_defaults_are_disabled_and_empty():
    settings = _settings()
    assert settings.PAYMENTS_ENABLED is False
    assert settings.PAYMENT_PROVIDER == "razorpay"
    assert settings.RAZORPAY_KEY_ID == ""
    assert settings.RAZORPAY_KEY_SECRET == ""
    assert settings.RAZORPAY_WEBHOOK_SECRET == ""
    assert settings.CREDIT_PACKS == []
    assert settings.MAX_OPEN_ORDERS_PER_USER == 5


def test_credit_packs_parse_from_json_string_and_list():
    raw = json.dumps([PACK, {**PACK, "id": "pro", "name": "Pro", "credits": 500}])
    from_json = _settings(CREDIT_PACKS=raw)
    assert from_json.CREDIT_PACKS == [
        CreditPack(**PACK),
        CreditPack(**{**PACK, "id": "pro", "name": "Pro", "credits": 500}),
    ]

    from_list = _settings(CREDIT_PACKS=[PACK])
    assert from_list.credit_pack("starter") == CreditPack(**PACK)
    assert from_list.credit_pack("missing") is None


def test_empty_credit_packs_string_is_allowed():
    assert _settings(CREDIT_PACKS="  ").CREDIT_PACKS == []
    assert _settings(CREDIT_PACKS=None).CREDIT_PACKS == []


def test_duplicate_pack_ids_are_rejected():
    with pytest.raises(ValueError, match="duplicate pack id"):
        _settings(CREDIT_PACKS=[PACK, {**PACK, "name": "Another"}])


@pytest.mark.parametrize(
    "bad_pack",
    [
        {**PACK, "id": ""},
        {**PACK, "id": "bad id"},
        {**PACK, "id": "x" * 65},
        {**PACK, "name": "   "},
        {**PACK, "name": "x" * 121},
        {**PACK, "price_paise": 0},
        {**PACK, "price_paise": -100},
        {**PACK, "price_paise": 99},
        {**PACK, "price_paise": 10.5},
        {**PACK, "price_paise": "10000"},
        {**PACK, "price_paise": True},
        {**PACK, "credits": 0},
        {**PACK, "credits": -1},
        {**PACK, "credits": 1_000_001},
        {**PACK, "credits": "100"},
        {**PACK, "credits": 1.5},
        {**PACK, "extra": "nope"},
    ],
)
def test_invalid_pack_entries_are_rejected(bad_pack):
    with pytest.raises(ValueError):
        _settings(CREDIT_PACKS=[bad_pack])


def test_invalid_credit_packs_json_is_rejected():
    with pytest.raises(ValueError, match="CREDIT_PACKS"):
        _settings(CREDIT_PACKS="{not json")
    with pytest.raises(ValueError, match="CREDIT_PACKS"):
        _settings(CREDIT_PACKS='{"id": "not-a-list"}')
    with pytest.raises(ValueError, match="CREDIT_PACKS"):
        _settings(CREDIT_PACKS='["not-an-object"]')
    with pytest.raises(ValueError, match="at most 50"):
        _settings(
            CREDIT_PACKS=[
                {**PACK, "id": f"pack{i}"} for i in range(51)
            ]
        )


def test_max_open_orders_bounds():
    assert _settings(MAX_OPEN_ORDERS_PER_USER=1).MAX_OPEN_ORDERS_PER_USER == 1
    assert _settings(MAX_OPEN_ORDERS_PER_USER=100).MAX_OPEN_ORDERS_PER_USER == 100
    with pytest.raises(ValueError):
        _settings(MAX_OPEN_ORDERS_PER_USER=0)
    with pytest.raises(ValueError):
        _settings(MAX_OPEN_ORDERS_PER_USER=101)


def test_payment_provider_is_normalised_and_limited_to_razorpay():
    assert _settings(PAYMENT_PROVIDER=" Razorpay ").PAYMENT_PROVIDER == "razorpay"
    with pytest.raises(ValueError):
        _settings(PAYMENT_PROVIDER="stripe")


@pytest.mark.parametrize(
    "field",
    ["RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_WEBHOOK_SECRET"],
)
def test_enabled_payments_require_real_razorpay_values(field):
    with pytest.raises(ValueError, match=field):
        _settings(**_enabled_kwargs(**{field: ""}))
    with pytest.raises(ValueError, match=field):
        _settings(**_enabled_kwargs(**{field: "   "}))
    with pytest.raises(ValueError, match=field):
        _settings(**_enabled_kwargs(**{field: "change_me..."}))
    with pytest.raises(ValueError, match=field):
        _settings(**_enabled_kwargs(**{field: "change_me"}))
    with pytest.raises(ValueError, match=field):
        _settings(**_enabled_kwargs(**{field: "CHANGE_ME_... ..."}))


def test_enabled_payments_accepts_valid_test_configuration():
    settings = _settings(**_enabled_kwargs())
    assert settings.PAYMENTS_ENABLED is True
    assert settings.RAZORPAY_KEY_ID == "rzp_test_fakekeyid"
    assert settings.CREDIT_PACKS == [CreditPack(**PACK)]


def test_disabled_payments_allow_empty_credentials():
    settings = _settings(
        PAYMENTS_ENABLED=False,
        RAZORPAY_KEY_ID="",
        RAZORPAY_KEY_SECRET="",
        RAZORPAY_WEBHOOK_SECRET="",
    )
    assert settings.RAZORPAY_KEY_SECRET == ""


@pytest.mark.parametrize("app_env", ["development", "test"])
def test_live_key_is_refused_outside_production(app_env):
    with pytest.raises(ValueError, match="live key"):
        _settings(
            APP_ENV=app_env,
            RAZORPAY_KEY_ID="rzp_live_fake",
            RAZORPAY_KEY_SECRET="x",
            RAZORPAY_WEBHOOK_SECRET="y",
        )


def test_live_key_is_refused_outside_production_even_when_disabled():
    with pytest.raises(ValueError, match="live key"):
        _settings(APP_ENV="development", PAYMENTS_ENABLED=False, RAZORPAY_KEY_ID="rzp_live_fake")


def test_live_key_is_allowed_in_production():
    settings = _settings(
        **_prod_kwargs(
            **_enabled_kwargs(RAZORPAY_KEY_ID="rzp_live_fakekeyid")
        )
    )
    assert settings.APP_ENV == "production"
    assert settings.RAZORPAY_KEY_ID == "rzp_live_fakekeyid"


def test_test_key_in_production_logs_a_loud_startup_warning(caplog):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        settings = _settings(**_prod_kwargs(**_enabled_kwargs()))
    assert settings.APP_ENV == "production"
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    assert any("TEST MODE" in message for message in warnings)
    joined = "\n".join(warnings)
    assert "test-key-secret" not in joined
    assert "test-webhook-secret" not in joined


def test_both_env_examples_document_every_payment_setting():
    required_keys = {
        "PAYMENTS_ENABLED",
        "PAYMENT_PROVIDER",
        "RAZORPAY_KEY_ID",
        "RAZORPAY_KEY_SECRET",
        "RAZORPAY_WEBHOOK_SECRET",
        "CREDIT_PACKS",
        "MAX_OPEN_ORDERS_PER_USER",
    }
    for path in (APP_ENV_EXAMPLE, PROD_ENV_EXAMPLE):
        values = dotenv_values(path)
        assert required_keys <= set(values), path
        assert values["PAYMENTS_ENABLED"] == "False"
        assert values["PAYMENT_PROVIDER"] == "razorpay"
        assert values["CREDIT_PACKS"].strip() == "[]"
        assert "change_me" in values["RAZORPAY_KEY_ID"]
        assert "change_me" in values["RAZORPAY_KEY_SECRET"]
        assert "change_me" in values["RAZORPAY_WEBHOOK_SECRET"]
        assert not values["RAZORPAY_KEY_ID"].startswith("rzp_live_")
        assert not values["RAZORPAY_KEY_ID"].startswith("rzp_test_")


def test_production_compose_passes_the_env_file_to_backend_and_migrate():
    text = COMPOSE.read_text(encoding="utf-8")
    assert "env_file:" in text
    assert "- .env.production" in text
    # The shared anchor is merged into both backend-shaped services, so the
    # payment settings in .env.production reach the app and the migration job.
    assert "<<: *backend-env" in text
    assert "DATABASE_URL" not in COMPOSE.read_text(encoding="utf-8").split(
        "x-backend-env:"
    )[0]
