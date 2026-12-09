from .config import settings
from ._limiter import check_email_rate_limit, limiter
from .db_errors import (
    DATABASE_RETRY_AFTER_SECONDS,
    DATABASE_UNAVAILABLE_MESSAGE,
    classify_database_error,
)
from .errors import (
    _BY_CATEGORY,
    _EMBEDDING_HINT,
    _GENERIC,
    EmbeddingError,
    SafeError,
    client_message,
    log_and_client_message,
)

__all__ = [
    "_BY_CATEGORY",
    "_EMBEDDING_HINT",
    "_GENERIC",
    "DATABASE_RETRY_AFTER_SECONDS",
    "DATABASE_UNAVAILABLE_MESSAGE",
    "EmbeddingError",
    "SafeError",
    "check_email_rate_limit",
    "classify_database_error",
    "client_message",
    "limiter",
    "log_and_client_message",
    "settings",
]
