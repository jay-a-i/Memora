from fastapi import (
    APIRouter,
    Depends,
    status,
    HTTPException,
)
from fastapi.responses import Response
from fastapi.concurrency import run_in_threadpool

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from api.v1.utils.for_auth_api import hash_password
from db import get_db, User
from schemas import (
    LoginRequest, 
    SignUpRequest,
    UserResponse
)


router = APIRouter()


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    response_model=UserResponse,
    summary="New user sign up"
)
async def signup(
    response: Response,
    payload: SignUpRequest,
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

    return UserResponse(
        id=user.id,
        email=user.email,
        role=user.role,
        email_verified_at=user.email_verified_at
    )

@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    summary="Login for registered user",
)
async def login(
    response: Response,
    payload: LoginRequest,
    db: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/logout"
)
async def logout(
    payload,
    db: AsyncSession = Depends(get_db)
):
    pass


@router.get(
    "/me"
)
async def me(
    db: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/verify-email"
)
async def verify_email(
    db: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/forgot-password"
)
async def forgot_password(
    db: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/reset-password"
)
async def reset_password(
    db: AsyncSession = Depends(get_db)
):
    pass
