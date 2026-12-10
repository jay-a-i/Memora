import hashlib
import logging

from fastapi import HTTPException, status
from limits import parse
from limits.aio.storage import RedisStorage
from limits.aio.strategies import MovingWindowRateLimiter
from limits.errors import StorageError
from redis.exceptions import RedisError
from slowapi import Limiter
from slowapi.util import get_remote_address

from .config import settings

logger = logging.getLogger(__name__)


limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.REDIS_URL,
    # limits wraps Redis exceptions in StorageError when this is enabled, which
    # lets the application return a controlled 503 instead of a stack trace.
    storage_options={"wrap_exceptions": True},
    strategy="moving-window",
    headers_enabled=True,
)


_storage = RedisStorage(
    settings.REDIS_URL,
    implementation="redispy",
    wrap_exceptions=True,
)
_email_limiter = MovingWindowRateLimiter(_storage)
# Identity limits share the Redis storage and fail-closed policy but keep a
# separate limiter object. Tests and operators can inspect or replace one
# without changing the auth-email limits.
_user_limiter = MovingWindowRateLimiter(_storage)


async def check_user_rate_limit(
    user_id,
    limit: str,
    namespace: str,
    *,
    retry_after: int = 60,
) -> None:
    """Applies a per-user limit rather than a per-IP or per-email limit.

    The key is the authenticated user's UUID, so rotating IP addresses or
    sharing a NAT cannot multiply an account's allowance. Redis failures are
    never allowed to silently disable protection: they surface as a retryable
    503, matching the auth-email limiter.
    """
    key = f"{namespace}:{user_id}"

    try:
        allowed = await _user_limiter.hit(parse(limit), key)
    except (StorageError, RedisError) as exc:
        logger.error(
            "Rate-limit storage unavailable for user namespace %s: %s",
            namespace,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiting is temporarily unavailable. Please try again shortly.",
            headers={"Retry-After": "5"},
        ) from exc

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


async def check_email_rate_limit(
    email: str,
    limit: str = "3/hour",
    namespace: str = "email",
) -> None:

    normalised = email.lower().strip()
    digest = hashlib.sha256(normalised.encode("utf-8")).hexdigest()
    key = f"{namespace}:{digest}"

    try:
        allowed = await _email_limiter.hit(parse(limit), key)
    except (StorageError, RedisError) as exc:
        # Never fail open: an unavailable limiter must not silently disable
        # abuse protection. Surface a retryable service error instead.
        logger.error(
            "Rate-limit storage unavailable for namespace %s: %s",
            namespace,
            exc,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Rate limiting is temporarily unavailable. Please try again shortly.",
            headers={"Retry-After": "5"},
        ) from exc

    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
        )
