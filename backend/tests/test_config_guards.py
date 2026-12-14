"""Environment guard rails in core.config.Settings.

Development keeps the permissive historical behaviour; production refuses
to start on an insecure cookie, placeholder secrets, plaintext SMTP to a
remote relay, or silently-free model prices.
"""

from __future__ import annotations

import logging

import pytest

from core.config import Settings, warn_about_unknown_env_keys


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


def test_https_frontend_requires_a_secure_cookie_in_every_environment():
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(FRONTEND_URL="https://example.com", COOKIE_SECURE=False)

    Settings(FRONTEND_URL="https://example.com", COOKIE_SECURE=True)


def test_production_requires_a_secure_cookie_even_over_http():
    with pytest.raises(ValueError, match="COOKIE_SECURE"):
        Settings(**_prod_kwargs(COOKIE_SECURE=False, FRONTEND_URL="http://example.com"))


def test_production_rejects_placeholder_and_empty_secrets():
    for field in (
        "OPENROUTER_API_KEY",
        "COHERE_API_KEY",
        "TAVILY_API_KEY",
        "SMTP_PASSWORD",
        "LLM",
        "EMBEDDING_MODEL",
    ):
        with pytest.raises(ValueError, match=field):
            Settings(**_prod_kwargs(**{field: "change_me..."}))
    with pytest.raises(ValueError, match="TAVILY_API_KEY"):
        Settings(**_prod_kwargs(TAVILY_API_KEY=""))


def test_production_accepts_real_values():
    settings = Settings(**_prod_kwargs())
    assert settings.APP_ENV == "production"


def test_production_rejects_plaintext_smtp_to_a_remote_host():
    with pytest.raises(ValueError, match="SMTP_SECURITY"):
        Settings(**_prod_kwargs(SMTP_SECURITY="none", SMTP_HOST="smtp.example.com"))

    Settings(**_prod_kwargs(SMTP_SECURITY="none", SMTP_HOST="localhost"))
    Settings(**_prod_kwargs(SMTP_SECURITY="none", SMTP_HOST="127.0.0.1"))


def test_production_rejects_zero_prices_unless_explicitly_allowed():
    zero = {"test/llm": {"input_per_mtok_usd": "0", "output_per_mtok_usd": "2"}}
    with pytest.raises(ValueError, match="zero"):
        Settings(**_prod_kwargs(MODEL_PRICES=zero))

    Settings(**_prod_kwargs(MODEL_PRICES=zero, ALLOW_ZERO_PRICES=True))
    Settings(
        **_prod_kwargs(
            LLM="test/free-model:free",
            MODEL_PRICES={
                "test/free-model:free": {
                    "input_per_mtok_usd": "0",
                    "output_per_mtok_usd": "0",
                }
            },
        )
    )


def test_development_keeps_the_old_permissive_behaviour():
    settings = Settings(
        COOKIE_SECURE=False,
        OPENROUTER_API_KEY="change_me...",
        SMTP_SECURITY="none",
        SMTP_HOST="smtp.example.com",
        MODEL_PRICES={
            "test/llm": {"input_per_mtok_usd": "0", "output_per_mtok_usd": "0"}
        },
    )
    assert settings.APP_ENV == "development"


def test_zero_prices_for_the_configured_model_warn_in_every_environment(caplog):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        Settings(
            MODEL_PRICES={
                "test/llm": {"input_per_mtok_usd": "0", "output_per_mtok_usd": "0"}
            }
        )
    assert any(
        "zero" in record.getMessage().lower() for record in caplog.records
    )


def test_free_model_zero_prices_do_not_warn(caplog):
    with caplog.at_level(logging.WARNING, logger="core.config"):
        Settings(
            LLM="test/free-model:free",
            MODEL_PRICES={
                "test/free-model:free": {
                    "input_per_mtok_usd": "0",
                    "output_per_mtok_usd": "0",
                }
            },
        )
    assert not any("zero" in record.getMessage().lower() for record in caplog.records)


def test_unknown_env_keys_warn_with_a_suggestion(tmp_path, caplog):
    env_file = tmp_path / "app.env"
    env_file.write_text(
        "COOKIE_SECUR=true\nCOOKIE_SECURE=true\nTOTALLY_MADE_UP=1\n",
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING, logger="core.config"):
        warn_about_unknown_env_keys(env_file)

    messages = [record.getMessage() for record in caplog.records]
    assert any("COOKIE_SECUR" in m and "COOKIE_SECURE" in m for m in messages)
    assert any("TOTALLY_MADE_UP" in m for m in messages)
    assert not any("'COOKIE_SECURE' in" in m or m.startswith("Unknown setting 'COOKIE_SECURE'") for m in messages)


def test_missing_env_file_is_not_an_error(tmp_path):
    warn_about_unknown_env_keys(tmp_path / "does-not-exist.env")
