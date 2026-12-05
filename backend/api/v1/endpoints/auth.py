import logging
from datetime import datetime, timezone

from fastapi import (
    APIRouter,
    Depends,
    status,
    HTTPException,
    Response,
    BackgroundTasks,
)
from fastapi.concurrency import run_in_threadpool

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from core import settings
from services import send_email
from db import (
    get_db, User, 
    UserSession, AuthTokenPurpose
)
from api.v1.utils import (
    hash_password, verify_password,
    generate_auth_token,
)   
from api.v1.dependencies import (
    _create_session, get_current_user,
    get_current_session, _set_session_cookie, 
    _clear_session_cookie, issue_auth_token, 
    consume_auth_token, EMAIL_VERIFICATION_TTL,
    PASSWORD_RESET_TTL,
)
from schemas import (
    LoginRequest, 
    SignUpRequest,
    UserResponse,
    UserMetadata,
    ForgotPasswordRequest,
    ResetPasswordRequest,
    VerifyEmailRequest
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=UserResponse,
    summary="New user sign up",
)
async def signup(
    payload: SignUpRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):

    hashed_password = await run_in_threadpool(
        hash_password,
        payload.password.get_secret_value()
    )
    user = User(
            email=payload.email.lower().strip(),
            hashed_password=hashed_password,
        )
    db.add(user)
    try:
        await db.commit()
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered"
        )

    try:
        raw_token = await issue_auth_token(
            db, user.id, AuthTokenPurpose.EMAIL_VERIFICATION, EMAIL_VERIFICATION_TTL
        )
        background_tasks.add_task(
            send_email,
            to=user.email,
            subject="Verify your Memora email",
            html=f"<p><a href='{settings.FRONTEND_URL}/verify-email?token={raw_token}'>Verify email</a></p>",
        )
    except Exception:
        logger.exception("Failed to issue verification email for user %s", user.id)

    token = await _create_session(user=user, db=db)
    _set_session_cookie(response, token)

    return UserResponse(
        access_token=token,
        user_metadata=UserMetadata.model_validate(user),
    )


@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    summary="Login for registered user",
    response_model=UserResponse,
)
async def login(
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db)
):
    user = (
        await db.execute(select(User).where(
            User.email == payload.email.lower().strip()))
    ).scalar_one_or_none()

    if not user or not verify_password(
        hashed_password=user.hashed_password, 
        raw_password=payload.password.get_secret_value()
    ): 
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password"
        )

    token = await _create_session(user=user, db=db)
    _set_session_cookie(response, token)

    return UserResponse(
        access_token=token,
        user_metadata=UserMetadata.model_validate(user),
    )


@router.get(
    "/me",
    status_code=status.HTTP_200_OK,
    response_model=UserMetadata
)
async def me(
    user: User = Depends(get_current_user)
):
    return UserMetadata.model_validate(user)



@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(
    response: Response,
    pair: tuple[User, UserSession] = Depends(get_current_session),
    db: AsyncSession = Depends(get_db)
)-> None:
    _, session = pair
    session.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    _clear_session_cookie(response)
    return None



@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout_all(
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:
    await db.execute(
        update(UserSession)
        .where(
            UserSession.user_id == user.id,
            UserSession.revoked_at.is_(None),
        )
        .values(revoked_at=datetime.now(timezone.utc))
    )
    await db.commit()
    _clear_session_cookie(response)
    return None




@router.post(
    "/forgot-password",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a password reset link",
)
async def forgot_password(
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db)
):
    email = payload.email.lower().strip()

    user = (
        await db.execute(select(User).where(User.email == email))
        ).scalar_one_or_none()

    if user is not None:
        raw_token = await issue_auth_token(
            db, user.id, AuthTokenPurpose.PASSWORD_RESET, PASSWORD_RESET_TTL
        )
        background_tasks.add_task(
            send_email,
            to=user.email,
            subject="Reset your Memora password",
            html=(
                f"<p>Click to reset your password:</p>"
                f"<p><a href='{settings.FRONTEND_URL}/reset-password?token={raw_token}'>"
                f"Reset password</a></p>"
                f"<p>This link expires in 1 hour. If you didn't request it, ignore this email.</p>"
            ),
        )

    return {"message": "If an account with that email exists, a reset link has been sent."}


@router.post(
    "/reset-password",
    status_code=status.HTTP_200_OK,
    summary="Reset a password using an emailed token",
)
async def reset_password(
    payload: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db)
):
    auth_token = await consume_auth_token(
        db, payload.token, AuthTokenPurpose.PASSWORD_RESET
    )

    if auth_token is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This reset link is invalid or has expired"
        )

    user = await db.get(User, auth_token.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid reset token",
        )

    user.hashed_password = await run_in_threadpool(
        hash_password, payload.confirm_password.get_secret_value()
    )
    user.updated_at = datetime.now(timezone.utc)

    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(timezone.utc))
    )

    await db.commit()

    return {"message": "Password updated. Please log in again."}



@router.post(
    "/verify-email",
    status_code=status.HTTP_200_OK,
    summary="Verify email address using an emailed token",
)
async def verify_email(
    payload: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db),
):
    auth_token = await consume_auth_token(
        db, payload.token, AuthTokenPurpose.EMAIL_VERIFICATION
    )
    if auth_token is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This verification link is invalid or has expired.",
        )

    user = await db.get(User, auth_token.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, 
            detail="Invalid verification token."
        )

    if user.email_verified_at is None:
        user.email_verified_at = datetime.now(timezone.utc)
        await db.commit()

    return {"message": "Email verified."}