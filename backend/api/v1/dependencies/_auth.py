import hashlib
from typing import Final
from datetime import timedelta, datetime, timezone

from fastapi import Depends, status, HTTPException, Cookie, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from schemas import TokenResponse
from db import (
    get_db, User, UserSession,
    AuthToken, AuthTokenPurpose
)
from api.v1.utils.for_auth_api import (
    create_user_session_token_and_token_hash,
    hash_session_token, generate_auth_token
)


_SESSION_COOKIE_NAME: Final[str] = "memora_session"
_SESSION_PATH: Final[str] = "/"

_SESSION_TTL: Final[timedelta] = timedelta(days=7) #TTL = Time To Live
_SESSION_REFRESH_THRESHOLD: Final[timedelta] = timedelta(days=1)
_SESSION_ABSOLUTE_MAX: Final[timedelta] = timedelta(days=30)

_BEARER = HTTPBearer(auto_error=False)

EMAIL_VERIFICATION_TTL = timedelta(hours=24)
PASSWORD_RESET_TTL = timedelta(hours=1)      # OWASP: 15–60 min is enough[reference:6]


def _set_session_cookie(
    response: Response,
    token: TokenResponse,
    *,
    secure: bool = False
) -> None:
    response.set_cookie(
        key=_SESSION_COOKIE_NAME,
        value=token.access_token,
        max_age=int(_SESSION_ABSOLUTE_MAX.total_seconds()),
        path=_SESSION_PATH,
        domain=None,
        secure=secure,
        httponly=True,
        samesite="lax"
    )



def _clear_session_cookie(
    response: Response,
    *,
    secure: bool = False 
) -> None:
    response.delete_cookie(
        key=_SESSION_COOKIE_NAME,
        path=_SESSION_PATH,
        domain=None,
        secure=secure,
        httponly=True,
        samesite="lax"
    )



async def _create_session(
        user: User,
        ttl: timedelta = _SESSION_TTL,
        db: AsyncSession = Depends(get_db)
) -> TokenResponse:
    
    """Create user session token and token hash, 
       save the token in Datebase and return the raw token to the client.
       This is for login endpoint only"""
    
    token, token_hash = create_user_session_token_and_token_hash()
    session = UserSession(
        user_id=user.id,
        token_hash=token_hash,
        expires_at=datetime.now(timezone.utc) + ttl
    )

    db.add(session)

    await db.commit()
    await db.refresh(session)

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=int(ttl.total_seconds())
    )



async def get_current_session(
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER),
    session_cookie: str | None = Cookie(default=None),
    db: AsyncSession = Depends(get_db),
) -> tuple[User, UserSession]:
    raw_token = (
        credentials.credentials if credentials is not None
        else session_cookie
    )

    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token_hash = hash_session_token(credentials.credentials)
    stmt = (
        select(User, UserSession)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > func.now()
        )
    )

    row = (await db.execute(stmt)).one_or_none()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user, session = row
    now = datetime.now(timezone.utc)

    if session.expires_at - now < _SESSION_REFRESH_THRESHOLD:
        absolute_deadline = session.created_at + _SESSION_ABSOLUTE_MAX
        if now < absolute_deadline:
            session.expires_at = min(now + _SESSION_TTL, absolute_deadline)
            await db.commit()

    return (user, session)



async def get_current_user(
    pair: tuple[User, UserSession] = Depends(get_current_session)
) -> User:
    """Main dependency for every endpoint"""
    return pair[0]



async def issue_auth_token(
    db: AsyncSession,
    user_id,
    purpose: AuthTokenPurpose,
    ttl: timedelta,
) -> str:
    """Invalidate any live tokens for this purpose, then issue a fresh one."""
    now = datetime.now(timezone.utc)

    live = await db.execute(
        select(AuthToken).where(
            AuthToken.user_id == user_id,
            AuthToken.purpose == purpose.value,
            AuthToken.used_at.is_(None),
        )
    )
    for old in live.scalars():
        old.used_at = now

    raw, digest = generate_auth_token()
    db.add(AuthToken(
        user_id=user_id,
        purpose=purpose.value,
        token_hash=digest,
        expires_at=now + ttl,
    ))
    await db.commit()
    return raw


async def consume_auth_token(
    db: AsyncSession,
    raw_token: str,
    purpose: AuthTokenPurpose,
) -> AuthToken | None:
    """Atomically validate and mark a token used. Returns None if invalid."""
    digest = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)

    result = await db.execute(
        select(AuthToken).where(
            AuthToken.token_hash == digest,
            AuthToken.purpose == purpose.value,
            AuthToken.used_at.is_(None),
            AuthToken.expires_at > now,
        ).with_for_update()
    )
    token = result.scalar_one_or_none()
    if token is None:
        return None

    token.used_at = now
    return token