import hashlib
import logging
import math
import time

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
# Identity limits share the Redis storage and fail-closed policy but keep
# separate limiter objects. Tests and operators can inspect or replace one
# without changing the auth-email limits.
_user_limiter = MovingWindowRateLimiter(_storage)
_upload_ip_limiter = MovingWindowRateLimiter(_storage)
_payment_webhook_ip_limiter = MovingWindowRateLimiter(_storage)

# Generous per-IP allowance for the verified server-to-server webhook; provider
# retries and bursts of legitimate events must never be throttled in practice.
PAYMENT_WEBHOOK_IP_RATE_PER_MINUTE = 600


def _storage_unavailable(namespace: str, exc: Exception) -> HTTPException:
    logger.error(
        "Rate-limit storage unavailable for namespace %s: %s",
        namespace,
        exc,
    )
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Rate limiting is temporarily unavailable. Please try again shortly.",
        headers={"Retry-After": "5"},
    )


async def _retry_after_seconds(
    rate_limiter: MovingWindowRateLimiter,
    item,
    key: str,
    namespace: str,
) -> int:
    """Return the time until the moving window frees a slot.

    ``reset_time`` is when the oldest request in the window expires, which is
    when this client may try again. If storage cannot answer the stats query,
    fail closed rather than inventing a successful retry. For an unsupported
    strategy, fall back to the window length.
    """
    try:
        stats = await rate_limiter.get_window_stats(item, key)
    except (StorageError, RedisError) as exc:
        raise _storage_unavailable(namespace, exc) from exc
    except Exception:
        logger.warning(
            "Could not read rate-limit window stats for namespace %s; using the window length",
            namespace,
            exc_info=True,
        )
        return max(1, math.ceil(item.get_expiry()))

    return max(1, math.ceil(stats.reset_time - time.time()))


async def _check_rate_limit(
    rate_limiter: MovingWindowRateLimiter,
    limit: str,
    key: str,
    namespace: str,
) -> None:
    item = parse(limit)

    try:
        allowed = await rate_limiter.hit(item, key)
    except (StorageError, RedisError) as exc:
        raise _storage_unavailable(namespace, exc) from exc

    if not allowed:
        retry_after = await _retry_after_seconds(rate_limiter, item, key, namespace)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )


async def check_user_rate_limit(
    user_id,
    limit: str,
    namespace: str,
) -> None:
    """Applies a per-user limit rather than a per-IP or per-email limit.

    The key is the authenticated user's UUID, so rotating IP addresses or
    sharing a NAT cannot multiply an account's allowance. Redis failures are
    never allowed to silently disable protection: they surface as a retryable
    503, matching the auth-email limiter.
    """
    await _check_rate_limit(
        _user_limiter,
        limit,
        f"{namespace}:{user_id}",
        namespace,
    )


async def check_upload_ip_rate_limit(client_ip: str) -> None:
    """Pre-body per-IP gate for the upload route.

    The upload guard calls this before reading any multipart bytes, so a fake
    session cookie cannot force the server to spool a large body. The
    authenticated per-user hourly limit still runs in the endpoint.
    """
    await _check_rate_limit(
        _upload_ip_limiter,
        f"{settings.UPLOAD_IP_RATE_PER_MINUTE}/minute",
        f"upload-ip:{client_ip}",
        "upload-ip",
    )


async def check_payment_webhook_rate_limit(client_ip: str) -> None:
    """Per-IP gate for the payment webhook (generous, still bounded)."""
    await _check_rate_limit(
        _payment_webhook_ip_limiter,
        f"{PAYMENT_WEBHOOK_IP_RATE_PER_MINUTE}/minute",
        f"payment-webhook-ip:{client_ip}",
        "payment-webhook-ip",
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
