from fastapi import (
    APIRouter,
    Depends,
    status,
)

from sqlalchemy.ext.asyncio import AsyncSession

from db import get_db
from schemas import (
    LoginRequest, 
    SignUpRequest
)


router = APIRouter()


@router.post(
    "/signup",
    status_code=status.HTTP_200_OK,
    summary="New user sign up"
)
async def signup(
    payload: SignUpRequest,
    session: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/login",
    status_code=status.HTTP_200_OK,
    summary="Login for signed uo user",
)
async def login(
    payload: LoginRequest,
    session: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/logout"
)
async def logout(
    payload,
    session: AsyncSession = Depends(get_db)
):
    pass


@router.get(
    "/me"
)
async def me(
    session: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/verify-email"
)
async def verify_eamil(
    session: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/forgot-password"
)
async def forgot_password(
    session: AsyncSession = Depends(get_db)
):
    pass


@router.post(
    "/reset-password"
)
async def reset_password(
    session: AsyncSession = Depends(get_db)
):
    pass
