from fastapi import (
    APIRouter,
    Depends,
    status,
    HTTPException,
)

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.exc import IntegrityError

from api import _password_hasher, _verify_password
from db import get_db, User, UserSession
from schemas import (
    LoginRequest, 
    SignUpRequest
)


router = APIRouter()


@router.post(
    "/signup",
    status_code=status.HTTP_201_CREATED,
    summary="New user sign up"
)
async def signup(
    payload: SignUpRequest,
    db: AsyncSession = Depends(get_db)
):

    _hassed_password = _password_hasher(password=payload.password.get_secret_value())
    user = User(
            email=payload.email.lower().strip(),
            hashed_password=_hassed_password,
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

    return {
        "id": str(user.id)
    }

@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    summary="Login for registered user",
)
async def login(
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
