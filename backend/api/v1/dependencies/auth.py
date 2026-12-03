from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from db import User, UserSession

async def get_current_user(
    token_hash: str,
    db: AsyncSession,
):
    stmt = (
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .where(
            UserSession.token_hash == token_hash,
            UserSession.revoked_at.is_(None),
            UserSession.expires_at > func.now(),
        )       
    )

    result = await db.execute(stmt)
    return result.scalar_one_or_none()