import uuid


from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from db import ChatMessage 
from schemas import MessageRole


async def _load_history_page(
    db: AsyncSession,
    session_id: uuid.UUID,
    limit: int = 50,
    before_seq: int | None = None,
) -> tuple[list[ChatMessage], int | None]:

    limit = max(1, min(int(limit), 100))

    stmt = select(ChatMessage).where(
        ChatMessage.session_id == session_id
    )

    if before_seq is not None:
        stmt = stmt.where(ChatMessage.seq < before_seq)

    stmt = stmt.order_by(ChatMessage.seq.desc()).limit(limit + 1)

    result = await db.execute(stmt)
    rows = list(result.scalars().all())

    has_more = len(rows) > limit

    rows = rows[:limit]
    rows.reverse()

    next_before_seq = rows[0].seq if has_more and rows else None

    return rows, next_before_seq


async def _find_turn_message(
    db: AsyncSession,
    session_id: uuid.UUID,
    turn_id: str,
    role: str,
) -> ChatMessage | None:
    result = await db.execute(
        select(ChatMessage).where(
            ChatMessage.session_id == session_id,
            ChatMessage.turn_id == turn_id,
            ChatMessage.role == role,
        )
    )

    return result.scalar_one_or_none()


async def _find_oldest_unfinished_user_turn(
    db: AsyncSession,
    session_id: uuid.UUID,
) -> ChatMessage | None:
    """
    Finds the oldest user message that has no corresponding assistant
    response in the same session.

    A logical turn is identified by:
        session_id + turn_id

    The assistant response must use the same turn_id.
    """

    assistant = aliased(ChatMessage)

    assistant_exists = (
        select(1)
        .select_from(assistant)
        .where(
            assistant.session_id == ChatMessage.session_id,
            assistant.turn_id == ChatMessage.turn_id,
            assistant.role == MessageRole.ASSISTANT.value,
        )
        .exists()
    )

    stmt = (
        select(ChatMessage)
        .where(
            ChatMessage.session_id == session_id,
            ChatMessage.role == MessageRole.USER.value,
            ~assistant_exists,
        )
        .order_by(ChatMessage.seq.asc())
        .limit(1)
    )

    result = await db.execute(stmt)

    return result.scalar_one_or_none()


async def _claim_user_turn(
    db: AsyncSession,
    session_id: uuid.UUID,
    turn_id: str,
    content: str,
) -> bool:
    stmt = (
        insert(ChatMessage)
        .values(
            session_id=session_id,
            role=MessageRole.USER.value,
            content=content,
            turn_id=turn_id,
        )
        .on_conflict_do_nothing(constraint="uq_chat_messages_session_turn_role")
        .returning(ChatMessage.id)
    )
    inserted_id = (await db.execute(stmt)).scalar_one_or_none()
    await db.commit()
    return inserted_id is not None


async def _store_assistant_turn(
    db: AsyncSession,
    session_id: uuid.UUID,
    turn_id: str,
    content: str,
    sources: list[dict] | None = None,
) -> None:
    stmt = (
        insert(ChatMessage)
        .values(
            session_id=session_id,
            role=MessageRole.ASSISTANT.value,
            content=content,
            turn_id=turn_id,
            sources=sources or None,
        )
        .on_conflict_do_nothing(constraint="uq_chat_messages_session_turn_role")
    )
    await db.execute(stmt)