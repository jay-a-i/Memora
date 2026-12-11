import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

# backend/core/config.py -> parents[0]=core, parents[1]=backend
BACKEND_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """
    Configurations class for the whole project.
    """

    PROJECT_NAME: str
    BACKEND_VERSION: str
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
    MAX_DOCUMENTS_PER_USER: int = Field(default=50, ge=1)
    MAX_CONCURRENT_INGESTIONS_PER_USER: int = Field(default=3, ge=1)

    # API KEYS
    OPENROUTER_API_KEY: str
    COHERE_API_KEY: str
    TAVILY_API_KEY: str = ""

    # Models
    LLM: str
    EMBEDDING_MODEL: str

    # Embeddings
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

    @field_validator("SMTP_SECURITY", "LOG_FORMAT", mode="before")
    @classmethod
    def _normalise_choice(cls, value):
        if isinstance(value, str):
            return value.strip().lower()
        return value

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


settings = Settings()
