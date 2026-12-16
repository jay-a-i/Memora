"""The production Compose stack and its env template stay deployable.

These checks are deliberately structural: they pin the security-relevant
shape (only Caddy publishes ports, internal data network, noeviction,
migrate-before-backend, stop grace) without needing a server. The
multi-arch property of the pinned images was verified manually with
``docker buildx imagetools inspect`` (see deploy/README.md).
"""

from __future__ import annotations

from pathlib import Path

import yaml
from dotenv import dotenv_values

from core.config import BACKEND_DIR, Settings

REPO_ROOT = BACKEND_DIR.parent
COMPOSE_PATH = REPO_ROOT / "deploy" / "docker-compose.prod.yml"
ENV_EXAMPLE_PATH = REPO_ROOT / "deploy" / ".env.production.example"


def _compose() -> dict:
    return yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))


def test_stack_has_the_five_services_and_only_caddy_publishes_ports():
    services = _compose()["services"]
    assert set(services) == {"caddy", "backend", "postgres", "redis", "migrate"}

    published = {
        name: service.get("ports", []) for name, service in services.items()
    }
    assert published["postgres"] == []
    assert published["redis"] == []
    assert published["backend"] == []
    assert published["migrate"] == []
    caddy_ports = {str(entry).split(":")[0] for entry in published["caddy"]}
    assert caddy_ports == {"80", "443"}


def test_data_network_is_internal_and_named_volumes_exist():
    compose = _compose()
    assert compose["networks"]["data"]["internal"] is True
    assert set(compose["volumes"]) == {
        "pgdata",
        "uploads",
        "logs",
        "caddy_data",
        "caddy_config",
    }
    backend_volumes = {
        volume.split(":")[0] for volume in compose["services"]["backend"]["volumes"]
    }
    assert {"uploads", "logs"} <= backend_volumes


def test_backend_waits_for_healthy_data_and_completed_migration():
    depends_on = _compose()["services"]["backend"]["depends_on"]
    assert depends_on["postgres"]["condition"] == "service_healthy"
    assert depends_on["redis"]["condition"] == "service_healthy"
    assert depends_on["migrate"]["condition"] == "service_completed_successfully"

    migrate = _compose()["services"]["migrate"]
    assert migrate["command"] == ["alembic", "upgrade", "head"]
    assert migrate["depends_on"]["postgres"]["condition"] == "service_healthy"


def test_redis_never_evicts_rate_limit_keys_and_stays_session_only():
    command = _compose()["services"]["redis"]["command"]
    assert "--requirepass" in command
    assert "--appendonly no" in command
    assert "--maxmemory-policy noeviction" in command
    assert "allkeys-lru" not in command


def test_every_service_has_a_healthcheck_log_rotation_and_a_graceful_stop():
    compose = _compose()
    for name, service in compose["services"].items():
        if name == "migrate":
            continue  # one-shot: it has no long-running process to probe
        assert service.get("healthcheck"), name
        logging = service["logging"]
        assert logging["driver"] == "json-file"
        assert logging["options"]["max-size"] == "10m"
        assert logging["options"]["max-file"] == "5"
        assert service.get("restart") == "unless-stopped"

    grace = compose["services"]["backend"]["stop_grace_period"]
    seconds = int(str(grace).rstrip("s"))
    assert seconds >= 30


def test_env_example_covers_every_required_setting_with_placeholders():
    values = dotenv_values(ENV_EXAMPLE_PATH)
    required = {
        name
        for name, field in Settings.model_fields.items()
        if field.is_required()
    }
    assert required <= set(values)

    assert values["APP_ENV"] == "production"
    assert values["COOKIE_SECURE"].lower() == "true"
    assert values["DOMAIN"]
    for secret in (
        "OPENROUTER_API_KEY",
        "COHERE_API_KEY",
        "TAVILY_API_KEY",
        "SMTP_PASSWORD",
        "POSTGRES_PASSWORD",
        "REDIS_PASSWORD",
        "LLM",
        "EMBEDDING_MODEL",
    ):
        assert "change_me" in values[secret], secret


def test_a_filled_in_env_example_passes_the_production_guards():
    values = {
        key: (value or "")
        for key, value in dotenv_values(ENV_EXAMPLE_PATH).items()
        if value is not None
    }
    for key, value in values.items():
        if "change_me..." in value:
            values[key] = value.replace("change_me...", "test-secret")
    values["LLM"] = "test/llm"
    values["EMBEDDING_MODEL"] = "test/embedding"
    values["SMTP_FROM"] = "alerts@example.com"
    values["SMTP_USER"] = "alerts@example.com"
    # Via init kwargs (rather than the env source) the field wants a dict.
    values["MODEL_PRICES"] = {  # type: ignore[assignment]
        "test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"}
    }

    filled = Settings(**values)
    assert filled.APP_ENV == "production"
    assert filled.COOKIE_SECURE is True
