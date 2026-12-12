"""Operator-only credit administration.

There is deliberately no purchase or checkout endpoint in this task: credits
enter the ledger through a signup grant, a support adjustment (this endpoint),
or a future payment webhook that will reuse ``services.credits.grant``.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from api.v1.dependencies import get_current_admin
from db import User, get_db
from schemas import AdminCreditGrantRequest, AdminCreditGrantResponse
from services.credits import credits_as_text, get_balance, grant

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/credits/grant",
    response_model=AdminCreditGrantResponse,
    summary="Grant credit units to a user (idempotent)",
)
async def grant_credits(
    payload: AdminCreditGrantRequest,
    admin: User = Depends(get_current_admin),
    db: AsyncSession = Depends(get_db),
) -> AdminCreditGrantResponse:
    target = await db.get(User, payload.user_id)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    entry = await grant(
        db,
        target.id,
        payload.units,
        "adjustment",
        payload.idempotency_key,
        {"reason": payload.reason, "granted_by": str(admin.id)},
    )

    if entry.user_id != target.id:
        # (kind, ref) is globally unique. A key already used for another
        # account must not look like a successful grant for this one.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This idempotency key was already used for another account",
        )

    balance = await get_balance(db, target.id)
    logger.info(
        "Admin %s granted %s units to user %s (ref %s)",
        admin.id,
        entry.amount,
        target.id,
        payload.idempotency_key,
    )

    return AdminCreditGrantResponse(
        user_id=target.id,
        granted_units=int(entry.amount),
        balance_units=balance,
        balance_credits=credits_as_text(balance),
    )
