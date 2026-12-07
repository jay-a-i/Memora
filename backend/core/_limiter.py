import hashlib

from fastapi import HTTPException, status
from limits import parse
from limits.aio.storage import RedisStorage
from limits.aio.strategies import MovingWindowRateLimiter
from slowapi import Limiter
from slowapi.util import get_remote_address

from core import settings


limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=settings.REDIS_URL,
    strategy="moving-window",
    headers_enabled=True,
)


_storage = RedisStorage(settings.REDIS_URL, implementation="redispy")
_email_limiter = MovingWindowRateLimiter(_storage)


async def check_email_rate_limit(
    email: str,
    limit: str = "3/hour",
    namespace: str = "email",
) -> None:

    normalised = email.lower().strip()
    digest = hashlib.sha256(normalised.encode("utf-8")).hexdigest()
    key = f"{namespace}:{digest}"

    if not await _email_limiter.hit(parse(limit), key):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please try again later.",
        )