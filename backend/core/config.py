import difflib
import json
import logging
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# backend/core/config.py -> parents[0]=core, parents[1]=backend
BACKEND_DIR = Path(__file__).resolve().parents[1]

logger = logging.getLogger(__name__)

# LangGraph stops a run after this many super-steps. The chat endpoint and the
# startup worst-case cost log must use the same value.
GRAPH_RECURSION_LIMIT = 30

# A credit pack is an operator-configured purchasable bundle. Prices are
# integer paise (never floats) and credits are user-facing credits; stored
# units are credits * CREDIT_UNITS_PER_CREDIT. Bounds keep a typo in the env
# file from creating absurd orders or balances.
class CreditPack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(
        min_length=1,
        max_length=64,
        pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$",
    )
    name: str = Field(min_length=1, max_length=120)
    # Razorpay's minimum is INR 1.00 = 100 paise; the upper bound (INR 100,000)
    # is intentionally generous but blocks fat-fingered amounts.
    price_paise: int = Field(strict=True, ge=100, le=100_000_000)
    credits: int = Field(strict=True, ge=1, le=1_000_000)

    @field_validator("id", "name", mode="before")
    @classmethod
    def _strip_text(cls, value):
        if isinstance(value, str):
            return value.strip()
        return value


# OpenRouter's ``provider`` routing object accepts only these keys. Unknown
# keys, wrong types and negative prices fail startup instead of being ignored.
_OPENROUTER_PROVIDER_KEYS = frozenset(
    {
        "order",
        "only",
        "ignore",
        "allow_fallbacks",
        "require_parameters",
        "data_collection",
        "zdr",
        "quantizations",
        "sort",
        "max_price",
    }
)
_OPENROUTER_MAX_PRICE_KEYS = frozenset({"prompt", "completion", "request"})
_OPENROUTER_BOOL_KEYS = frozenset(
    {"allow_fallbacks", "require_parameters", "zdr"}
)
_OPENROUTER_LIST_KEYS = frozenset({"order", "only", "ignore", "quantizations"})
_OPENROUTER_SORT_VALUES = frozenset({"price", "throughput", "latency"})


def _validate_openrouter_provider_prefs(raw: dict) -> dict:
    """Validate and normalise OpenRouter's ``provider`` routing object.

    ``max_price`` numbers are checked with ``Decimal`` but stored as JSON
    numeric values (int/float) so they serialise as numbers, not strings or
    Decimal objects.
    """
    unknown = sorted(set(raw) - _OPENROUTER_PROVIDER_KEYS)
    if unknown:
        raise ValueError(
            "OPENROUTER_PROVIDER_PREFS has unknown key(s): "
            f"{', '.join(unknown)}. Allowed keys: "
            f"{', '.join(sorted(_OPENROUTER_PROVIDER_KEYS))}."
        )

    cleaned: dict[str, Any] = {}
    for key, value in raw.items():
        if key in _OPENROUTER_BOOL_KEYS:
            if not isinstance(value, bool):
                raise ValueError(
                    f"OPENROUTER_PROVIDER_PREFS.{key} must be a boolean."
                )
            cleaned[key] = value
        elif key == "data_collection":
            if not isinstance(value, str) or value not in ("allow", "deny"):
                raise ValueError(
                    'OPENROUTER_PROVIDER_PREFS.data_collection must be "allow" '
                    'or "deny".'
                )
            cleaned[key] = value
        elif key in _OPENROUTER_LIST_KEYS:
            if not isinstance(value, list) or not all(
                isinstance(item, str) for item in value
            ):
                raise ValueError(
                    f"OPENROUTER_PROVIDER_PREFS.{key} must be a list of strings."
                )
            cleaned[key] = list(value)
        elif key == "sort":
            if not isinstance(value, str) or value not in _OPENROUTER_SORT_VALUES:
                raise ValueError(
                    "OPENROUTER_PROVIDER_PREFS.sort must be one of "
                    "'price', 'throughput' or 'latency'."
                )
            cleaned[key] = value
        elif key == "max_price":
            if not isinstance(value, dict):
                raise ValueError(
                    "OPENROUTER_PROVIDER_PREFS.max_price must be an object with "
                    "prompt, completion and/or request prices."
                )
            unknown_prices = sorted(set(value) - _OPENROUTER_MAX_PRICE_KEYS)
            if unknown_prices:
                raise ValueError(
                    "OPENROUTER_PROVIDER_PREFS.max_price has unknown key(s): "
                    f"{', '.join(unknown_prices)}. Allowed keys: prompt, "
                    "completion, request."
                )
            prices: dict[str, int | float] = {}
            for price_key, price_value in value.items():
                if isinstance(price_value, bool) or not isinstance(
                    price_value, (int, float, Decimal)
                ):
                    raise ValueError(
                        f"OPENROUTER_PROVIDER_PREFS.max_price.{price_key} must "
                        "be a non-negative JSON number (not a string)."
                    )
                amount = Decimal(str(price_value))
                if not amount.is_finite() or amount < 0:
                    raise ValueError(
                        f"OPENROUTER_PROVIDER_PREFS.max_price.{price_key} must "
                        "be a finite, non-negative number."
                    )
                if isinstance(price_value, Decimal):
                    prices[price_key] = (
                        int(amount)
                        if amount == amount.to_integral_value()
                        else float(amount)
                    )
                else:
                    prices[price_key] = price_value
            cleaned[key] = prices
    return cleaned


class Settings(BaseSettings):
    """
    Configurations class for the whole project.
    """

    PROJECT_NAME: str
    BACKEND_VERSION: str
    # development keeps the historical permissive behaviour; production
    # additionally refuses insecure cookies, placeholder secrets, plaintext
    # SMTP to remote hosts and silently-free model prices (see the
    # environment guards model validator below).
    APP_ENV: Literal["development", "test", "production"] = "development"
    CORS_ORIGINS: Annotated[list[str], NoDecode]
    FRONTEND_URL: str
    REDIS_URL: str
    COOKIE_SECURE: bool = False
    # Comma-separated proxy addresses or CIDR ranges that Uvicorn may trust
    # when reading X-Forwarded-For. Never use "*" in production.
    FORWARDED_ALLOW_IPS: str = "127.0.0.1"

    # API documentation routes are disabled unless explicitly enabled.
    # app.openapi() still works in tests and tooling.
    ENABLE_API_DOCS: bool = False
    # Empty means stdout only. When set, logs are also written to this path
    # through a rotating handler (10 MB, 5 backups). Its directory must exist.
    LOG_FILE: str = ""
    LOG_FORMAT: Literal["text", "json"] = "text"

    # Database
    DATABASE_URL: str
    DB_ECHO: bool
    DB_POOL_SIZE: int = Field(gt=0)
    DB_MAX_OVERFLOW: int = Field(ge=-1)
    # How long a request may wait for a pooled connection. This is not the
    # TCP/DNS connect timeout, which is DB_CONNECT_TIMEOUT below.
    DB_POOL_TIMEOUT: float = Field(default=10.0, gt=0)
    # asyncpg refuses to wait longer than this to establish a connection,
    # including DNS resolution. The asyncpg default is 60s, which made a DNS
    # hiccup look like a one-minute hang. Fail fast and let the client retry.
    DB_CONNECT_TIMEOUT: float = Field(default=10.0, gt=0)
    DB_POOL_RECYCLE: int = Field(default=1800, ge=0)
    DB_POOL_PRE_PING: bool = True

    # AuthEmail (SMTP = Simple Mail Transfer Protocol)
    SMTP_HOST: str
    SMTP_PORT: int = 587
    SMTP_FROM: str
    SMTP_USER: str
    SMTP_PASSWORD: str
    # starttls = explicit upgrade (normally port 587), ssl = implicit TLS
    # (normally port 465), none = plaintext (local relay or tests only).
    SMTP_SECURITY: Literal["starttls", "ssl", "none"] = "starttls"
    # Delivery is retried in the background task. Signup still succeeds if mail
    # fails; the user can request another verification link.
    SMTP_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    SMTP_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    SMTP_RETRY_BASE_SECONDS: float = Field(default=1.0, ge=0)
    SMTP_RETRY_MAX_SECONDS: float = Field(default=5.0, ge=0)

    # Per-user limits for expensive, authenticated endpoints. These are
    # independent of the per-IP SlowAPI limits on the auth routes: rotating a
    # source IP must not multiply an account's allowance.
    CHAT_RATE_PER_MINUTE: int = Field(default=20, ge=1)
    CHAT_RATE_PER_DAY: int = Field(default=300, ge=1)
    UPLOAD_RATE_PER_HOUR: int = Field(default=10, ge=1)
    # Applied by the pure-ASGI upload guard before any multipart body is read,
    # so even a fake session cookie cannot spend MAX_UPLOAD_BYTES per request.
    UPLOAD_IP_RATE_PER_MINUTE: int = Field(default=30, ge=1)
    # Bound on the chat request's messages list. Only the last message is
    # used, but the whole list is parsed first, so cap it at the schema.
    CHAT_MAX_MESSAGES: int = Field(default=50, ge=1)
    # Bound on every non-multipart request body, enforced by the pure-ASGI
    # JSON body guard before parsing (Content-Length and streamed bytes).
    MAX_JSON_BODY_BYTES: int = Field(default=1_048_576, ge=1)
    MAX_DOCUMENTS_PER_USER: int = Field(default=50, ge=1)
    MAX_CONCURRENT_INGESTIONS_PER_USER: int = Field(default=3, ge=1)

    # API KEYS
    OPENROUTER_API_KEY: str
    COHERE_API_KEY: str
    TAVILY_API_KEY: str = ""

    # Models
    LLM: str
    EMBEDDING_MODEL: str

    # Credits. Stored amounts are integer credit units (BIGINT); conversions
    # use Decimal in services/pricing.py, never float. One user-facing credit
    # is CREDIT_UNITS_PER_CREDIT units. CREDIT_UNITS_PER_USD says how many
    # units one US dollar of provider spend is worth, and MARKUP scales the
    # raw provider cost before conversion.
    # One unit is $0.000001 of provider spend before markup.
    CREDIT_UNITS_PER_USD: int = Field(default=1_000_000, gt=0)
    # One user-facing credit is $0.01 of charged value at MARKUP=1.
    CREDIT_UNITS_PER_CREDIT: int = Field(default=10_000, gt=0)
    MARKUP: Decimal = Field(default=Decimal("1.0"), gt=0)
    # USD per million tokens for every model the app may call, as decimal
    # strings. An unknown model must fail at startup instead of billing zero.
    MODEL_PRICES: dict[str, dict[str, str]]
    # Optional OpenRouter ``provider`` routing object sent with every model
    # request. Empty means send nothing and keep OpenRouter's default routing.
    OPENROUTER_PROVIDER_PREFS: Annotated[dict[str, Any], NoDecode] = Field(
        default_factory=dict
    )
    # Production refuses zero prices (except :free models) unless this is
    # explicitly set; every environment warns when the configured LLM would
    # bill at zero.
    ALLOW_ZERO_PRICES: bool = False
    # Flat charge for one successful Tavily web search: about $0.01 at
    # MARKUP=1. Set this from the real Tavily price; it is not a token cost.
    WEB_SEARCH_CREDIT_UNITS: int = Field(default=10_000, ge=0)
    # Before each model call the turn's recorded cost is checked against this
    # cap (about $0.25 at MARKUP=1). The final answer is returned without
    # calling the model once it is reached; the last call can push the total
    # above the cap by at most that one call's cost.
    MAX_TURN_CREDIT_UNITS: int = Field(default=250_000, ge=0)
    # A chat run starts only with at least this many units (about $0.02 at
    # MARKUP=1); below it the API returns 402 before any streaming begins.
    MIN_CREDIT_UNITS_TO_START: int = Field(default=20_000, ge=0)
    # In-process per-user cap on simultaneous chat runs. This is intentionally
    # not shared between processes; the backend is single-process by design.
    MAX_CONCURRENT_RUNS_PER_USER: int = Field(default=2, ge=1)
    # Opt-in trial credit granted when an email is verified. Zero disables it.
    SIGNUP_GRANT_UNITS: int = Field(default=0, ge=0)
    # Append-only JSONL log of settlements that failed every retry, replayed
    # by scripts/replay_unsettled.py. Relative to the working directory.
    UNSETTLED_LOG_PATH: str = "logs/unsettled_usage.jsonl"

    # Payments (provider-neutral credit purchases). Disabled by default: when
    # false the checkout, verify and webhook routes return 404 and nothing is
    # sent to a provider. Keys and pack prices live only in env/config.
    PAYMENTS_ENABLED: bool = False
    PAYMENT_PROVIDER: Literal["razorpay"] = "razorpay"
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    CREDIT_PACKS: Annotated[list[CreditPack], NoDecode] = Field(default_factory=list)
    # Maximum local orders in status "created" per user in a rolling hour.
    MAX_OPEN_ORDERS_PER_USER: int = Field(default=5, ge=1, le=100)

    # Embeddings
    # Cohere embedding price in USD per million tokens, charged to users at
    # ingestion time (see services/pricing.embedding_cost_units). Required:
    # there is no safe default to guess from.
    EMBEDDING_PRICE_PER_MTOK_USD: Decimal
    # Minimum balance required to start an upload (about $0.02 at MARKUP=1);
    # below it the upload endpoint returns 402 before reading the body.
    MIN_CREDIT_UNITS_TO_UPLOAD: int = Field(default=20_000, ge=0)
    EMBEDDING_DIMENSIONS: int = Field(gt=0)
    EMBEDDING_BATCH_SIZE: int = Field(gt=0)
    # The SDK's built-in retries are disabled, so these govern every call.
    # Retry-After is honored but capped by EMBEDDING_RETRY_MAX_SECONDS so a
    # large provider value cannot stall an ingestion slot indefinitely.
    EMBEDDING_TIMEOUT_SECONDS: float = Field(default=30.0, gt=0)
    EMBEDDING_MAX_ATTEMPTS: int = Field(default=3, ge=1, le=10)
    EMBEDDING_RETRY_BASE_SECONDS: float = Field(default=1.0, ge=0)
    EMBEDDING_RETRY_MAX_SECONDS: float = Field(default=8.0, ge=0)

    # Ingestion
    MAX_UPLOAD_BYTES: int = Field(gt=0)
    CHUNK_SIZE: int = Field(gt=0)
    CHUNK_OVERLAP: int = Field(ge=0)
    INGEST_BATCH_SIZE: int = Field(gt=0)
    # Per-process cap on simultaneous ingestion pipelines. Conversion and
    # embedding happen outside a database session, but each pipeline still
    # uses CPU, memory and a Cohere request, so unbounded fan-out is unsafe.
    INGEST_CONCURRENCY: int = Field(default=2, ge=1, le=16)
    # A running pipeline renews its database lease. Recovery only reclaims a
    # PROCESSING row after this many seconds without a heartbeat, so a crashed
    # process is recovered without stealing a healthy long-running conversion.
    INGEST_LEASE_SECONDS: int = Field(default=120, ge=30)
    # How often the in-process recovery loop looks for expired leases. This is
    # not a distributed scheduler; see README deployment limitations.
    INGEST_RECOVERY_INTERVAL_SECONDS: int = Field(default=60, ge=10)
    # Upper bound on how long shutdown waits for detached status writes and
    # file cleanup. A worker thread that is still converting cannot be killed;
    # after this timeout the lease remains recoverable on the next start.
    INGEST_SHUTDOWN_TIMEOUT_SECONDS: float = Field(default=10.0, gt=0)
    # This backend assumes one process: SessionLock, the ingestion limiter and
    # the in-process recovery loop are not shared. Uvicorn reads WEB_CONCURRENCY
    # automatically; values above 1 only trigger a startup warning and are not
    # a supported way to scale.
    WEB_CONCURRENCY: int = Field(default=1, ge=1)
    # Used or expired rows are deleted in bounded batches. The interval only
    # controls housekeeping; token validation never depends on the purge.
    AUTH_TOKEN_PURGE_INTERVAL_SECONDS: int = Field(default=3600, ge=60)
    AUTH_TOKEN_PURGE_BATCH_SIZE: int = Field(default=1000, ge=1, le=10000)
    # Untrusted parser and spend limits. A document that exceeds one of these
    # is marked FAILED with a client-safe message that states the limit.
    MAX_PDF_PAGES: int = Field(default=500, ge=1)
    MAX_DOCX_UNCOMPRESSED_BYTES: int = Field(default=100 * 1024 * 1024, ge=1)
    MAX_DOCX_ENTRIES: int = Field(default=2000, ge=1)
    # A normal DOCX compresses XML at roughly 5-20x. Higher ratios indicate a
    # zip bomb, so reject before python-docx expands it.
    MAX_DOCX_COMPRESSION_RATIO: int = Field(default=100, ge=1)
    # Bounds Cohere spend and row count for one upload.
    MAX_CHUNKS_PER_DOCUMENT: int = Field(default=5000, ge=1)
    # The recovery loop removes files in UPLOAD_DIR older than this that have
    # no PROCESSING document row. Covers a crash between persisting a file and
    # committing its row, and conversion output left by an interrupted attempt.
    UPLOAD_ORPHAN_MAX_AGE_SECONDS: int = Field(default=86400, ge=60)
    UPLOAD_DIR: str
    ALLOWED_EXTENSIONS: Annotated[list[str], NoDecode]
    EXTRACT_IMAGES: bool

    # Agent
    MAX_CONTEXT_TOKENS: int = Field(gt=0)
    # Hard cap on one model reply. The turn cap is checked only between
    # calls, so this bounds how far one call can push a turn over it.
    MAX_OUTPUT_TOKENS_PER_CALL: int = Field(default=2048, ge=64)
    TOOL_CHOICE: str
    PARALLEL_TOOL_CALL: bool
    # web_search sends model-authored queries to a third party. Queries longer
    # than this are rejected before leaving the server.
    WEB_SEARCH_MAX_QUERY_CHARS: int = Field(default=200, ge=20)
    # While the graph is silent, emit an SSE comment frame at this cadence. It
    # must stay comfortably below the frontend's 60-second idle watchdog and
    # any reverse-proxy idle timeout. Comment frames do not create events.
    SSE_KEEPALIVE_SECONDS: float = Field(default=15.0, gt=0)

    # Checkpointer
    CHECKPOINTER_POOL_SIZE: int = Field(gt=0)
    CHECKPOINTER_TIMEOUT: float = Field(gt=0)

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / "app.env",
        extra="ignore",
    )

    @field_validator(
        "OPENROUTER_API_KEY",
        "COHERE_API_KEY",
        mode="before",
    )
    @classmethod
    def validate_required_keys(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("This API key cannot be empty.")
        return value.strip()

    @field_validator(
        "SMTP_SECURITY",
        "LOG_FORMAT",
        "APP_ENV",
        "PAYMENT_PROVIDER",
        mode="before",
    )
    @classmethod
    def _normalise_choice(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

    @field_validator("OPENROUTER_PROVIDER_PREFS", mode="before")
    @classmethod
    def parse_openrouter_provider_prefs(cls, value):
        if value is None:
            return {}
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return {}
            try:
                value = json.loads(text)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "OPENROUTER_PROVIDER_PREFS must be a valid JSON object: "
                    f"{exc.msg}."
                ) from exc
        if not isinstance(value, dict):
            raise ValueError(
                "OPENROUTER_PROVIDER_PREFS must be a JSON object (dict)."
            )
        return _validate_openrouter_provider_prefs(value)

    @field_validator("CREDIT_PACKS", mode="before")
    @classmethod
    def parse_credit_packs(cls, value):
        if value is None:
            return []
        if isinstance(value, str):
            value = value.strip()
            if not value:
                return []
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise ValueError(
                    "CREDIT_PACKS must be a JSON list of "
                    '{"id", "name", "price_paise", "credits"} objects.'
                ) from exc
        if not isinstance(value, (list, tuple)):
            raise ValueError(
                "CREDIT_PACKS must be a JSON list of "
                '{"id", "name", "price_paise", "credits"} objects.'
            )
        if len(value) > 50:
            raise ValueError("CREDIT_PACKS can contain at most 50 packs.")
        for item in value:
            if not isinstance(item, (dict, CreditPack)):
                raise ValueError(
                    "CREDIT_PACKS entries must be objects with id, name, "
                    "price_paise and credits."
                )
        return list(value)

    @field_validator(
        "RAZORPAY_KEY_ID",
        "RAZORPAY_KEY_SECRET",
        "RAZORPAY_WEBHOOK_SECRET",
        mode="after",
    )
    @classmethod
    def _strip_provider_credentials(cls, value: str) -> str:
        return value.strip()

    @field_validator("CORS_ORIGINS", "ALLOWED_EXTENSIONS", mode="before")
    @classmethod
    def parse_string_lists(cls, value):
        if isinstance(value, str):
            value = value.strip()

            if not value:
                return []

            if value.startswith("["):
                try:
                    value = json.loads(value)
                except json.JSONDecodeError as e:
                    raise ValueError("Invalid JSON list.") from e
            else:
                value = value.split(",")

        if not isinstance(value, (list, tuple)):
            raise TypeError("Expected a list or comma-separated string.")

        if not all(isinstance(item, str) for item in value):
            raise ValueError("Every list item must be a string.")

        return [item.strip() for item in value if item.strip()]

    @field_validator("CORS_ORIGINS", mode="after")
    @classmethod
    def _normalise_origins(cls, values: list[str]) -> list[str]:
        """Origins are compared exactly, so remove cosmetic trailing slashes."""
        return [value.rstrip("/") for value in values]

    @field_validator("FRONTEND_URL", mode="after")
    @classmethod
    def _normalise_frontend_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if not value:
            raise ValueError("FRONTEND_URL cannot be empty.")
        return value

    @field_validator("DATABASE_URL")
    @classmethod
    def _require_async_driver(cls, v: str) -> str:
        v = v.strip()

        if v.startswith("postgres://"):
            v = v.replace("postgres://", "postgresql+asyncpg://", 1)

        elif v.startswith("postgresql://"):
            v = v.replace("postgresql://", "postgresql+asyncpg://", 1)

        if not v.startswith("postgresql+asyncpg://"):
            raise ValueError("DATABASE_URL must use PostgreSQL with the asyncpg driver.")

        return v

    @field_validator("LLM", "EMBEDDING_MODEL", mode="after")
    @classmethod
    def _reject_blank_model_id(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Must put an LLM and Embedding model in app.env")
        return v.strip()

    @model_validator(mode="after")
    def _check_chunk_overlap(self) -> "Settings":
        if self.CHUNK_OVERLAP >= self.CHUNK_SIZE:
            raise ValueError(
                f"CHUNK_OVERLAP ({self.CHUNK_OVERLAP}) must be less than "
                f"CHUNK_SIZE ({self.CHUNK_SIZE})"
            )
        return self

    @model_validator(mode="after")
    def _warn_below_cost_markup(self) -> "Settings":
        """A markup below 1 sells usage for less than provider cost."""
        if self.MARKUP < 1:
            logger.warning(
                "MARKUP=%s is below 1.0; LLM usage will be sold below "
                "provider cost.",
                self.MARKUP,
            )
        return self

    @model_validator(mode="after")
    def _check_model_prices(self) -> "Settings":
        """Refuse to start when a callable model has no usable price.

        Billing an unknown model at zero would silently give away usage, so
        the configured LLM must be present and every entry must contain two
        finite, non-negative decimal strings.
        """
        if self.LLM not in self.MODEL_PRICES:
            raise ValueError(
                f"MODEL_PRICES must contain an entry for LLM ({self.LLM!r}); "
                "an unknown model would be billed at zero."
            )

        for model, prices in self.MODEL_PRICES.items():
            for key in ("input_per_mtok_usd", "output_per_mtok_usd"):
                if key not in prices:
                    raise ValueError(f"MODEL_PRICES[{model!r}] is missing {key!r}.")
                try:
                    value = Decimal(str(prices[key]))
                except (InvalidOperation, ValueError) as exc:
                    raise ValueError(
                        f"MODEL_PRICES[{model!r}][{key!r}] must be a decimal string."
                    ) from exc
                if not value.is_finite() or value < 0:
                    raise ValueError(
                        f"MODEL_PRICES[{model!r}][{key!r}] must be finite and non-negative."
                    )

        return self

    @model_validator(mode="after")
    def _check_openrouter_provider_prefs(self) -> "Settings":
        """Refuse a provider price cap above what the app bills."""
        max_price = self.OPENROUTER_PROVIDER_PREFS.get("max_price")
        if not max_price:
            return self
        llm_prices = self.MODEL_PRICES.get(self.LLM, {})
        for price_key, model_key in (
            ("prompt", "input_per_mtok_usd"),
            ("completion", "output_per_mtok_usd"),
        ):
            if price_key not in max_price or model_key not in llm_prices:
                continue
            cap = Decimal(str(max_price[price_key]))
            billed = Decimal(str(llm_prices[model_key]))
            if cap > billed:
                raise ValueError(
                    f"OPENROUTER_PROVIDER_PREFS.max_price.{price_key} "
                    f"({max_price[price_key]}) is higher than the billed "
                    f"MODEL_PRICES[{self.LLM!r}].{model_key} "
                    f"({llm_prices[model_key]}); a provider could cost more "
                    "than the app bills."
                )
        return self

    @model_validator(mode="after")
    def _check_credit_packs(self) -> "Settings":
        seen: set[str] = set()
        for pack in self.CREDIT_PACKS:
            if pack.id in seen:
                raise ValueError(
                    f"CREDIT_PACKS contains duplicate pack id {pack.id!r}."
                )
            seen.add(pack.id)
        return self

    @model_validator(mode="after")
    def _check_payment_settings(self) -> "Settings":
        key_id = self.RAZORPAY_KEY_ID
        # Live keys are real money. Refuse them outside production even when
        # payments are disabled, so a copied dev env file cannot accidentally
        # point a local server at the live account.
        if key_id.startswith("rzp_live_") and self.APP_ENV != "production":
            raise ValueError(
                "RAZORPAY_KEY_ID is a live key (rzp_live_...); live keys are "
                "refused unless APP_ENV=production."
            )

        if self.PAYMENTS_ENABLED:
            for field in (
                "RAZORPAY_KEY_ID",
                "RAZORPAY_KEY_SECRET",
                "RAZORPAY_WEBHOOK_SECRET",
            ):
                value = str(getattr(self, field) or "")
                if not value or value.lower().startswith("change_me"):
                    raise ValueError(
                        f"{field} must be set to a real value when "
                        "PAYMENTS_ENABLED=true (empty or change_me placeholder "
                        "found)."
                    )

        # Rehearsing with test keys on the production server is allowed, but
        # it must be impossible to miss in the logs.
        if self.APP_ENV == "production" and key_id.startswith("rzp_test_"):
            logger.warning(
                "PAYMENTS ARE IN RAZORPAY TEST MODE: RAZORPAY_KEY_ID is a "
                "rzp_test_ key while APP_ENV=production. No real money will be "
                "captured; switch to live keys before accepting real payments."
            )
        return self

    def credit_pack(self, pack_id: str) -> CreditPack | None:
        """Return the configured pack with ``pack_id``, if any."""
        for pack in self.CREDIT_PACKS:
            if pack.id == pack_id:
                return pack
        return None

    @model_validator(mode="after")
    def _check_environment_guards(self) -> "Settings":
        """Refuse configurations that would silently leak or under-bill.

        The HTTPS-cookie rule applies everywhere: a frontend served over
        HTTPS with a non-Secure session cookie hands the cookie to any
        plaintext downgrade on the same host. Production adds placeholder
        secrets, plaintext SMTP to remote relays (credentials and reset
        tokens would cross the network in cleartext) and zero model prices.
        """
        if self.FRONTEND_URL.startswith("https://") and not self.COOKIE_SECURE:
            raise ValueError(
                "COOKIE_SECURE must be true when FRONTEND_URL uses https://; "
                "otherwise the session cookie is sent over plaintext HTTP."
            )

        # Every environment: say so when the configured model bills at zero.
        llm_prices = self.MODEL_PRICES.get(self.LLM, {})
        try:
            llm_is_zero_priced = all(
                Decimal(str(llm_prices[key])) == 0
                for key in ("input_per_mtok_usd", "output_per_mtok_usd")
            )
        except (InvalidOperation, KeyError, ValueError):
            llm_is_zero_priced = False
        if llm_is_zero_priced and not self.LLM.endswith(":free"):
            logger.warning(
                "MODEL_PRICES for the configured LLM (%s) are both zero; "
                "LLM usage will be billed at zero units.",
                self.LLM,
            )

        if self.APP_ENV != "production":
            return self

        if not self.COOKIE_SECURE:
            raise ValueError("COOKIE_SECURE must be true in production.")

        for field in (
            "OPENROUTER_API_KEY",
            "COHERE_API_KEY",
            "TAVILY_API_KEY",
            "SMTP_PASSWORD",
            "LLM",
            "EMBEDDING_MODEL",
        ):
            value = str(getattr(self, field) or "").strip()
            if not value or value.startswith("change_me"):
                raise ValueError(
                    f"{field} must be set to a real value in production "
                    "(empty or a change_me placeholder found)."
                )

        if self.SMTP_SECURITY == "none" and self.SMTP_HOST.strip().lower() not in (
            "localhost",
            "127.0.0.1",
        ):
            raise ValueError(
                "SMTP_SECURITY=none is only allowed for a local relay in "
                "production (SMTP_HOST must be localhost or 127.0.0.1); "
                "credentials and password-reset tokens would otherwise be "
                "sent in cleartext."
            )

        if not self.ALLOW_ZERO_PRICES:
            for model, prices in self.MODEL_PRICES.items():
                if model.endswith(":free"):
                    continue
                for key in ("input_per_mtok_usd", "output_per_mtok_usd"):
                    if Decimal(str(prices[key])) == 0:
                        raise ValueError(
                            f"MODEL_PRICES[{model!r}][{key!r}] is zero; set a "
                            "real price, use a :free model id, or set "
                            "ALLOW_ZERO_PRICES=true to bill this model at zero."
                        )

        if not self.ALLOW_ZERO_PRICES and not self.OPENROUTER_PROVIDER_PREFS.get(
            "max_price"
        ):
            logger.warning(
                "OPENROUTER_PROVIDER_PREFS has no max_price while "
                "APP_ENV=production and ALLOW_ZERO_PRICES is false; OpenRouter "
                "provider prices are uncapped and a provider could cost more "
                "than the billed MODEL_PRICES."
            )
        return self


# libpq sslmode values and the asyncpg ``ssl`` parameter each accepts.
# asyncpg has no "allow" mode; libpq's allow (try plaintext, then SSL)
# degrades to prefer.
_SSLMODE_TO_ASYNCPG_SSL = {
    "disable": "disable",
    "allow": "prefer",
    "prefer": "prefer",
    "require": "require",
    "verify-ca": "verify-ca",
    "verify-full": "verify-full",
}


def asyncpg_database_url(database_url: str) -> str:
    """Derive the asyncpg URL from a DATABASE_URL carrying ``sslmode``.

    Managed-Postgres URLs (Neon/Supabase/RDS style) append libpq's
    ``?sslmode=require``, which Alembic and the psycopg checkpointer accept
    but asyncpg rejects with a TypeError on connect. This maps ``sslmode``
    to asyncpg's ``ssl`` parameter and drops ``sslmode`` (and any existing
    ``ssl``); URLs without ``sslmode`` pass through unchanged, and the
    caller's original string remains the one used for psycopg/Alembic.
    """
    parts = urlsplit(database_url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    sslmode_values = [value for key, value in query if key == "sslmode"]
    if not sslmode_values:
        return database_url

    sslmode = sslmode_values[-1].strip().lower()
    mapped = _SSLMODE_TO_ASYNCPG_SSL.get(sslmode)
    if mapped is None:
        raise ValueError(
            f"Unsupported sslmode {sslmode_values[-1]!r} in DATABASE_URL; "
            f"expected one of {sorted(_SSLMODE_TO_ASYNCPG_SSL)}."
        )
    remaining = [(k, v) for k, v in query if k not in ("sslmode", "ssl")]
    remaining.append(("ssl", mapped))
    return urlunsplit(parts._replace(query=urlencode(remaining)))


def warn_about_unknown_env_keys(env_path: Path = BACKEND_DIR / "app.env") -> None:
    """Warn about keys in ``app.env`` that Settings will silently ignore.

    ``extra="ignore"`` keeps unknown keys non-fatal, but a typo such as
    ``COOKIE_SECUR=true`` would otherwise disable a guard without a trace.
    Suggests the closest field name; never raises storage errors (a missing
    file simply means env vars carry the configuration).
    """
    try:
        lines = env_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return

    fields = set(Settings.model_fields)
    seen: set[str] = set()
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if not key or key in seen or key in fields:
            continue
        seen.add(key)
        message = f"Unknown setting {key!r} in {env_path.name} will be ignored."
        suggestion = difflib.get_close_matches(key, fields, n=1)
        if suggestion:
            message += f" Did you mean {suggestion[0]!r}?"
        logger.warning(message)


settings = Settings()
warn_about_unknown_env_keys()
