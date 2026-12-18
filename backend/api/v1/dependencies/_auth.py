import hashlib
from datetime import UTC, datetime, timedelta
from typing import Final

from fastapi import Cookie, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.utils import (
    create_user_session_token_and_token_hash,
    generate_auth_token,
    hash_session_token,
)
from core import check_user_rate_limit, settings
from db import AuthToken, AuthTokenPurpose, User, UserSession, get_db

_SESSION_COOKIE_NAME: Final[str] = "memora_session"
_SESSION_PATH: Final[str] = "/"

_SESSION_TTL: Final[timedelta] = timedelta(days=7)  # TTL = Time To Live
_SESSION_REFRESH_THRESHOLD: Final[timedelta] = timedelta(days=1)
_SESSION_ABSOLUTE_MAX: Final[timedelta] = timedelta(days=30)


EMAIL_VERIFICATION_TTL = timedelta(hours=24)
PASSWORD_RESET_TTL = timedelta(hours=1)  # OWASP: 15–60 min is enough[reference:6]


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=_SESSION_COOKIE_NAME,
        value=token,
        max_age=int(_SESSION_ABSOLUTE_MAX.total_seconds()),
        path=_SESSION_PATH,
        domain=None,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite="lax",
    )


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=_SESSION_COOKIE_NAME,
        path=_SESSION_PATH,
        domain=None,
        secure=settings.COOKIE_SECURE,
        httponly=True,
        samesite="lax",
    )


async def _create_session(
    user: User, ttl: timedelta = _SESSION_TTL, db: AsyncSession = Depends(get_db)
) -> str:
    """Create user session token and token hash.

    Save the hash in the database and return the raw token so the caller can
    place it in the HttpOnly cookie. The raw token must never be serialized
    into a response body.
    """

    token, token_hash = create_user_session_token_and_token_hash()
    session = UserSession(
        user_id=user.id, token_hash=token_hash, expires_at=datetime.now(UTC) + ttl
    )

    db.add(session)

    await db.commit()
    await db.refresh(session)

    return token


async def get_current_session(
    session_cookie: str | None = Cookie(default=None, alias=_SESSION_COOKIE_NAME),
    db: AsyncSession = Depends(get_db),
) -> tuple[User, UserSession]:

    if not session_cookie:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    token_hash = hash_session_token(session_cookie)
    stmt = (
        select(User, UserSession)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > func.now(),
        )
    )

    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )

    user, session = row
    now = datetime.now(UTC)

    if session.expires_at - now < _SESSION_REFRESH_THRESHOLD:
        absolute_deadline = session.created_at + _SESSION_ABSOLUTE_MAX
        if now < absolute_deadline:
            session.expires_at = min(now + _SESSION_TTL, absolute_deadline)
            await db.commit()

    return (user, session)


async def get_current_user(pair: tuple[User, UserSession] = Depends(get_current_session)) -> User:
    """Main dependency for every endpoint"""
    return pair[0]


EMAIL_NOT_VERIFIED_CODE: Final[str] = "email_not_verified"


async def get_verified_user(user: User = Depends(get_current_user)) -> User:
    """Require a confirmed email address before spend-bearing actions.

    The code is part of the response body so the frontend can offer the
    resend action without parsing English text. Reads (history, listings) use
    ``get_current_user`` instead and stay available to unverified accounts.
    """
    if user.email_verified_at is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": EMAIL_NOT_VERIFIED_CODE,
                "message": "Verify your email address to use this feature.",
            },
        )
    return user


async def get_current_admin(user: User = Depends(get_current_user)) -> User:
    """Require the admin role for operator-only endpoints."""
    if user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin access required",
        )
    return user


async def _apply_billing_rate_limit(user: User) -> User:
    await check_user_rate_limit(user.id, "60/minute", "billing")
    return user


async def enforce_billing_rate_limit(
    user: User = Depends(get_current_user),
) -> User:
    """Apply the shared per-account limiter to billing reads.

    Reads stay available to unverified accounts (like history and listings);
    only spend-bearing actions require a confirmed email.
    """
    return await _apply_billing_rate_limit(user)


async def enforce_billing_checkout_rate_limit(
    user: User = Depends(get_current_user),
) -> User:
    """Shared billing limiter plus a confirmed email for spend-bearing actions."""
    await _apply_billing_rate_limit(user)
    return await get_verified_user(user)


async def enforce_chat_rate_limit(
    user: User = Depends(get_verified_user),
) -> User:
    """Applies the per-account chat allowances before any LLM work starts."""
    await check_user_rate_limit(
        user.id,
        f"{settings.CHAT_RATE_PER_MINUTE}/minute",
        "chat-minute",
    )
    await check_user_rate_limit(
        user.id,
        f"{settings.CHAT_RATE_PER_DAY}/day",
        "chat-day",
    )
    return user


async def enforce_upload_rate_limit(
    user: User = Depends(get_verified_user),
) -> User:
    """Applies the per-account upload allowance before a file is persisted."""
    await check_user_rate_limit(
        user.id,
        f"{settings.UPLOAD_RATE_PER_HOUR}/hour",
        "upload-hour",
    )
    return user


async def issue_auth_token(
    db: AsyncSession,
    user_id,
    purpose: AuthTokenPurpose,
    ttl: timedelta,
) -> str:
    """Invalidate any live tokens for this purpose, then issue a fresh one."""
    now = datetime.now(UTC)

    live = await db.execute(
        select(AuthToken).where(
            AuthToken.user_id == user_id,
            AuthToken.purpose == purpose.value,
            AuthToken.used_at.is_(None),
        )
    )
    for old in live.scalars():
        old.used_at = now

    # Flush the UPDATEs before the INSERT so the partial unique index
    # (user_id, purpose) WHERE used_at IS NULL cannot see two live rows.
    await db.flush()

    raw, digest = generate_auth_token()
    db.add(
        AuthToken(
            user_id=user_id,
            purpose=purpose.value,
            token_hash=digest,
            expires_at=now + ttl,
        )
    )
    await db.commit()
    return raw


async def consume_auth_token(
    db: AsyncSession,
    raw_token: str,
    purpose: AuthTokenPurpose,
) -> AuthToken | None:
    """Atomically validate and mark a token used. Returns None if invalid."""
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(UTC)

    result = await db.execute(
        select(AuthToken)
        .where(
            AuthToken.token_hash == digest,
            AuthToken.purpose == purpose.value,
            AuthToken.used_at.is_(None),
            AuthToken.expires_at > now,
        )
        .with_for_update()
    )
    token = result.scalar_one_or_none()
    if token is None:
        return None

    token.used_at = now
    return token
