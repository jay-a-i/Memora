import logging
from datetime import UTC, datetime

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
    status,
)
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.dependencies import (
    EMAIL_VERIFICATION_TTL,
    PASSWORD_RESET_TTL,
    _clear_session_cookie,
    _create_session,
    _set_session_cookie,
    consume_auth_token,
    get_current_session,
    get_current_user,
    issue_auth_token,
)
from api.v1.utils import _hasher, hash_password, thread_id_for, verify_password
from core import check_email_rate_limit, limiter, settings
from db import AuthTokenPurpose, ChatSession, User, UserSession, get_db
from schemas import (
    DeleteAccountRequest,
    ForgotPasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    SignUpRequest,
    UserMetadata,
    UserResponse,
    VerificationResponse,
    VerifyEmailRequest,
)
from services import grant, send_email

logger = logging.getLogger(__name__)
router = APIRouter()
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing-equalization")


def _queue_email(
    background_tasks: BackgroundTasks,
    *,
    to: str,
    subject: str,
    html: str,
) -> bool:
    """Schedule a background send.

    Returns False only when the task could not be queued. Delivery failures
    happen after the response and are handled (and retried) by ``send_email``.
    """
    try:
        background_tasks.add_task(send_email, to=to, subject=subject, html=html)
        return True
    except Exception:
        logger.exception("Could not queue %r email", subject)
        return False


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=UserResponse,
    summary="New user sign up",
)
@limiter.limit("5/hour")  # IP Based ratelimiting
async def signup(
    request: Request,
    payload: SignUpRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    username = payload.username.strip().lower()
    email = payload.email.lower().strip()
    await check_email_rate_limit(
        email, limit="2/hour", namespace="signup"
    )  # email based rate limiting

    hashed_password = await run_in_threadpool(hash_password, payload.password.get_secret_value())
    user = User(
        username=username,
        email=email,
        hashed_password=hashed_password,
    )
    db.add(user)
    try:
        await db.commit()
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        # Determine whether it was the username or email that conflicted
        existing_user = (
            await db.execute(select(User).where(User.username == username))
        ).scalar_one_or_none()
        if existing_user:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Username is already taken"
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Email is already registered"
        )

    try:
        raw_token = await issue_auth_token(
            db, user.id, AuthTokenPurpose.EMAIL_VERIFICATION, EMAIL_VERIFICATION_TTL
        )
    except Exception:
        # Signup itself succeeded above. The user can request another link from
        # "/auth/resend-verification", so a mail/token failure is not fatal.
        logger.exception("Failed to issue verification email for user %s", user.id)
        await db.rollback()
    else:
        _queue_email(
            background_tasks,
            to=user.email,
            subject="Verify your Memora email",
            html=f"<p><a href='{settings.FRONTEND_URL}/verify-email?token={raw_token}'>Verify email</a></p>",
        )

    token = await _create_session(user=user, db=db)
    _set_session_cookie(response, token)

    return UserResponse(
        user_metadata=UserMetadata.model_validate(user),
    )


@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    summary="Login for registered user",
    response_model=UserResponse,
)
@limiter.limit("5/minute")  # IP based ratelimiting
async def login(
    request: Request, payload: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)
):
    username_or_email = payload.username_or_email.lower().strip()
    await check_email_rate_limit(username_or_email, limit="20/hour", namespace="login")

    # Look up by username OR email
    if "@" in username_or_email:
        user = (
            await db.execute(select(User).where(User.email == username_or_email))
        ).scalar_one_or_none()
    else:
        user = (
            await db.execute(select(User).where(User.username == username_or_email))
        ).scalar_one_or_none()

    if user is None:
        # Burnnig similar Argon2 time as a real verification so response time
        # does not reveal whether the account exists or not.
        await run_in_threadpool(verify_password, _DUMMY_HASH, payload.password.get_secret_value())
        raise HTTPException(401, "Incorrect username or password")

    is_valid = await run_in_threadpool(
        verify_password, user.hashed_password, payload.password.get_secret_value()
    )

    if not is_valid:
        raise HTTPException(401, "Incorrect username or password")

    token = await _create_session(user=user, db=db)
    _set_session_cookie(response, token)

    return UserResponse(
        user_metadata=UserMetadata.model_validate(user),
    )


@router.get("/me", status_code=status.HTTP_200_OK, response_model=UserMetadata)
async def me(user: User = Depends(get_current_user)):
    return UserMetadata.model_validate(user)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
)
async def logout(
    response: Response,
    pair: tuple[User, UserSession] = Depends(get_current_session),
    db: AsyncSession = Depends(get_db),
) -> None:
    _, session = pair
    session.revoked_at = datetime.now(UTC)
    await db.commit()
    _clear_session_cookie(response)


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
        .values(revoked_at=datetime.now(UTC))
    )
    await db.commit()
    _clear_session_cookie(response)


@router.post(
    "/forgot-password",
    response_model=VerificationResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a password reset link",
)
@limiter.limit("5/hour")
async def forgot_password(
    request: Request,
    response: Response,
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> VerificationResponse:

    email = payload.email.lower().strip()

    await check_email_rate_limit(email, limit="3/hour", namespace="pwreset")

    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()

    if user is not None:
        raw_token = await issue_auth_token(
            db, user.id, AuthTokenPurpose.PASSWORD_RESET, PASSWORD_RESET_TTL
        )
        _queue_email(
            background_tasks,
            to=user.email,
            subject="Reset your Memora password",
            html=(
                f"<p>Click to reset your password:</p>"
                f"<p><a href='{settings.FRONTEND_URL}/reset-password?token={raw_token}'>"
                f"Reset password</a></p>"
                f"<p>This link expires in 1 hour. If you didn't request it, ignore this email.</p>"
            ),
        )

    return VerificationResponse(
        message="If an account with this email exists, a reset link has been sent."
    )


@router.post(
    "/reset-password",
    status_code=status.HTTP_200_OK,
    response_model=VerificationResponse,
    summary="Reset a password using an emailed token",
)
@limiter.limit("3/hour")  # IP Based RateLimiting
async def reset_password(
    request: Request,
    response: Response,
    payload: ResetPasswordRequest,
    db: AsyncSession = Depends(get_db),
) -> VerificationResponse:

    auth_token = await consume_auth_token(db, payload.token, AuthTokenPurpose.PASSWORD_RESET)

    if auth_token is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This reset link is invalid or has expired",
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
    user.updated_at = datetime.now(UTC)

    await db.execute(
        update(UserSession)
        .where(UserSession.user_id == user.id, UserSession.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    )

    await db.commit()

    return VerificationResponse(message="Password updated. Please log in again.")


@router.post(
    "/verify-email",
    status_code=status.HTTP_200_OK,
    response_model=VerificationResponse,
    summary="Verify email address using an emailed token",
)
@limiter.limit("10/hour")  # IP Based RateLimiting
async def verify_email(
    request: Request,
    response: Response,
    payload: VerifyEmailRequest,
    db: AsyncSession = Depends(get_db),
) -> VerificationResponse:

    auth_token = await consume_auth_token(db, payload.token, AuthTokenPurpose.EMAIL_VERIFICATION)
    if auth_token is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This verification link is invalid or has expired.",
        )

    user = await db.get(User, auth_token.user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid verification token."
        )

    was_unverified = user.email_verified_at is None
    if was_unverified:
        user.email_verified_at = datetime.now(UTC)

    # Commit unconditionally: consume_auth_token marked the token used, and
    # that state must persist even when the account was already verified.
    await db.commit()

    # The trial grant is opt-in (default 0). Only the transition from
    # unverified to verified grants, and the ref makes it idempotent even if
    # this request is retried. Verification must stand if billing fails.
    if was_unverified and settings.SIGNUP_GRANT_UNITS > 0:
        try:
            await grant(
                db,
                user.id,
                settings.SIGNUP_GRANT_UNITS,
                "grant",
                f"signup:{user.id}",
                {"reason": "signup"},
            )
        except Exception:
            logger.error(
                "Failed to grant %s signup credits to user %s; verification "
                "stands. Repair with POST /admin/credits/grant using "
                "units=%s and idempotency_key='signup:%s'; the (kind, ref) "
                "ledger key makes a repeated repair idempotent.",
                settings.SIGNUP_GRANT_UNITS,
                user.id,
                settings.SIGNUP_GRANT_UNITS,
                user.id,
                exc_info=True,
            )
            await db.rollback()

    return VerificationResponse(message="Email verified")


@router.post(
    "/resend-verification",
    status_code=status.HTTP_200_OK,
    response_model=VerificationResponse,
    summary="Resend the email verification link",
)
@limiter.limit("5/hour")  # IP Based RateLimiting
async def resend_verification(
    request: Request,
    response: Response,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> VerificationResponse:

    if user.email_verified_at is not None:
        return VerificationResponse(message="Email is already verified")

    await check_email_rate_limit(user.email, limit="3/hour", namespace="resend-verify")

    raw_token = await issue_auth_token(
        db, user.id, AuthTokenPurpose.EMAIL_VERIFICATION, EMAIL_VERIFICATION_TTL
    )

    if not _queue_email(
        background_tasks,
        to=user.email,
        subject="Verify your Memora email",
        html=(
            f"<p>Click to verify your email:</p>"
            f"<p><a href='{settings.FRONTEND_URL}/verify-email?token={raw_token}'>"
            f"Verify email</a></p>"
            f"<p>This link expires in 24 hours. If you didn't request it, ignore this email.</p>"
        ),
    ):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not send the verification email right now. Please try again later.",
            headers={"Retry-After": "60"},
        )

    return VerificationResponse(message="A new verification link has been sent to your email.")


@router.delete(
    "/account",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Permanently delete the authenticated user's account",
)
@limiter.limit("5/hour")
async def delete_account(
    request: Request,
    payload: DeleteAccountRequest,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> None:

    is_valid = await run_in_threadpool(
        verify_password,
        user.hashed_password,
        payload.password.get_secret_value(),
    )
    if not is_valid:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Incorrect password.",
        )

    logger.warning("Account deletion requested for user %s", user.id)

    session_ids = (
        (await db.execute(select(ChatSession.id).where(ChatSession.user_id == user.id)))
        .scalars()
        .all()
    )

    checkpointer = request.app.state.checkpointer
    for sid in session_ids:
        try:
            await checkpointer.adelete_thread(thread_id_for(sid))
        except Exception:
            logger.exception("Failed to delete checkpointer thread for session %s", sid)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Could not complete deletion. Please try again.",
            )

    await db.delete(user)
    await db.commit()

    _clear_session_cookie(response)
