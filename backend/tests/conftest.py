"""Shared pytest configuration.

Tests must never reach the real database, Redis, LLM, embedding or SMTP
services. Environment values below are deliberately fake and are injected
before application modules import ``core.settings``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

TEST_ENV = {
    "PROJECT_NAME": "MEMORA-TEST",
    "BACKEND_VERSION": "test",
    "CORS_ORIGINS": '["http://localhost:3000"]',
    "FRONTEND_URL": '"http://localhost:3000/"',
    "REDIS_URL": "redis://localhost:6399/15",
    "COOKIE_SECURE": "false",
    "FORWARDED_ALLOW_IPS": "127.0.0.1",
    "ENABLE_API_DOCS": "false",
    "LOG_FILE": "",
    "LOG_FORMAT": "text",
    # Integration runs set TEST_DATABASE_URL to a disposable pgvector database.
    # Point the application's own engine at it too, so startup/runtime checks
    # (AsyncSessionLocal, verify_embedding_dimensions, AuthTokenPurger) never
    # drift to the fake unit-test URL. Unit runs keep the unreachable fake URL.
    "DATABASE_URL": os.environ.get(
        "TEST_DATABASE_URL",
        "postgresql+asyncpg://test:test@localhost:5432/memora_test",
    ),
    "DB_ECHO": "false",
    "DB_POOL_SIZE": "5",
    "DB_MAX_OVERFLOW": "0",
    "DB_POOL_TIMEOUT": "5",
    "DB_CONNECT_TIMEOUT": "5",
    "DB_POOL_RECYCLE": "1800",
    "DB_POOL_PRE_PING": "true",
    "SMTP_HOST": "smtp.invalid",
    "SMTP_PORT": "587",
    "SMTP_FROM": "test@example.com",
    "SMTP_USER": "test@example.com",
    "SMTP_PASSWORD": "test-only",
    "SMTP_SECURITY": "starttls",
    "SMTP_TIMEOUT_SECONDS": "10",
    "SMTP_MAX_ATTEMPTS": "3",
    "SMTP_RETRY_BASE_SECONDS": "1",
    "SMTP_RETRY_MAX_SECONDS": "5",
    "OPENROUTER_API_KEY": "test-openrouter-key",
    "COHERE_API_KEY": "test-cohere-key",
    "TAVILY_API_KEY": "",
    "LLM": "test/llm",
    "EMBEDDING_MODEL": "test/embedding",
    "MODEL_PRICES": '{"test/llm": {"input_per_mtok_usd": "1", "output_per_mtok_usd": "2"}}',
    "OPENROUTER_PROVIDER_PREFS": "",
    "CREDIT_UNITS_PER_USD": "1000000",
    "CREDIT_UNITS_PER_CREDIT": "10000",
    "MARKUP": "1.0",
    "WEB_SEARCH_CREDIT_UNITS": "10000",
    "MAX_TURN_CREDIT_UNITS": "250000",
    "MIN_CREDIT_UNITS_TO_START": "20000",
    "MAX_CONCURRENT_RUNS_PER_USER": "2",
    "SIGNUP_GRANT_UNITS": "0",
    "PAYMENTS_ENABLED": "false",
    "PAYMENT_PROVIDER": "razorpay",
    "RAZORPAY_KEY_ID": "",
    "RAZORPAY_KEY_SECRET": "",
    "RAZORPAY_WEBHOOK_SECRET": "",
    "CREDIT_PACKS": "[]",
    "MAX_OPEN_ORDERS_PER_USER": "5",
    "EMBEDDING_PRICE_PER_MTOK_USD": "0.02",
    "EMBEDDING_DIMENSIONS": "1536",
    "EMBEDDING_BATCH_SIZE": "32",
    "EMBEDDING_TIMEOUT_SECONDS": "30",
    "EMBEDDING_MAX_ATTEMPTS": "3",
    "EMBEDDING_RETRY_BASE_SECONDS": "1",
    "EMBEDDING_RETRY_MAX_SECONDS": "8",
    "MAX_PDF_PAGES": "500",
    "MAX_DOCX_UNCOMPRESSED_BYTES": "104857600",
    "MAX_DOCX_ENTRIES": "2000",
    "MAX_DOCX_COMPRESSION_RATIO": "100",
    "MAX_CHUNKS_PER_DOCUMENT": "5000",
    "UPLOAD_ORPHAN_MAX_AGE_SECONDS": "86400",
    "CHAT_RATE_PER_MINUTE": "20",
    "CHAT_RATE_PER_DAY": "300",
    "UPLOAD_RATE_PER_HOUR": "10",
    "UPLOAD_IP_RATE_PER_MINUTE": "30",
    "MAX_DOCUMENTS_PER_USER": "50",
    "MAX_CONCURRENT_INGESTIONS_PER_USER": "3",
    "MAX_UPLOAD_BYTES": "26214400",
    "CHUNK_SIZE": "1000",
    "CHUNK_OVERLAP": "200",
    "INGEST_BATCH_SIZE": "500",
    "INGEST_CONCURRENCY": "2",
    "INGEST_LEASE_SECONDS": "120",
    "INGEST_RECOVERY_INTERVAL_SECONDS": "60",
    "INGEST_SHUTDOWN_TIMEOUT_SECONDS": "10",
    "WEB_CONCURRENCY": "1",
    "AUTH_TOKEN_PURGE_INTERVAL_SECONDS": "3600",
    "AUTH_TOKEN_PURGE_BATCH_SIZE": "1000",
    "UPLOAD_DIR": "temp_uploads",
    "ALLOWED_EXTENSIONS": '[".pdf", ".txt", ".md", ".docx"]',
    "EXTRACT_IMAGES": "false",
    "MAX_CONTEXT_TOKENS": "12000",
    "MAX_OUTPUT_TOKENS_PER_CALL": "2048",
    "TOOL_CHOICE": "auto",
    "PARALLEL_TOOL_CALL": "true",
    "WEB_SEARCH_MAX_QUERY_CHARS": "200",
    "SSE_KEEPALIVE_SECONDS": "15",
    "CHECKPOINTER_POOL_SIZE": "5",
    "CHECKPOINTER_TIMEOUT": "30",
}

for key, value in TEST_ENV.items():
    os.environ[key] = value

import pytest  # noqa: E402

from core import limiter as limiter_module  # noqa: E402


@pytest.fixture(autouse=True)
def disable_slowapi() -> None:
    """Endpoint tests must not talk to Redis through the SlowAPI decorator."""
    previous = limiter_module.enabled
    limiter_module.enabled = False
    try:
        yield
    finally:
        limiter_module.enabled = previous
