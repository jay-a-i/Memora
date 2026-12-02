import json
import uuid
import asyncio
from typing import Any

from langchain_core.messages import (
    HumanMessage, 
    AIMessage,
)

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from db import ChatMessage 
from schemas import MessageRole


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload)}\n\n"


def thread_id_for(session_id: Any) -> str:
    return str(session_id)


def _content_as_text(content: object) -> str:
    if isinstance(content, str):
        return content

    if isinstance(content, list):
        return "".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict)
        )
    return ""


def _checkpoint_answer_for_turn(
    messages: list,
    turn_id: str,
) -> str | None:
    """
    Extract the completed assistant answer belonging to one logical turn.

    Never inspect messages belonging to subsequent turns.
    """

    turn_index = next(
        (
            index
            for index, message in enumerate(messages)
            if isinstance(message, HumanMessage)
            and message.id == turn_id
        ),
        None,
    )

    if turn_index is None:
        return None

    end_index = len(messages)

    # Stop when the next user turn begins.
    for index in range(turn_index + 1, len(messages)):
        if isinstance(messages[index], HumanMessage):
            end_index = index
            break

    turn_messages = messages[turn_index + 1:end_index]

    last_assistant_message = next(
        (
            message
            for message in reversed(turn_messages)
            if isinstance(message, AIMessage)
        ),
        None,
    )

    if last_assistant_message is None:
        return None

    # An assistant message with outstanding tool calls isn't a final answer.
    if last_assistant_message.tool_calls:
        return None

    answer = _content_as_text(last_assistant_message.content)

    return answer or None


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


def _source_key(source: dict) -> tuple:
    """
    Stable identity for a retrieved source.

    The agent can search more than once per turn, so the same chunk may be
    reported by several `sources` events. Document plus chunk identifies it;
    the label is a fallback for the rare payload that omits document_id.
    """
    document_id = source.get("document_id")
    return (
        document_id if document_id else source.get("label"),
        source.get("chunk"),
    )


def _merge_sources(collected: list[dict], incoming: object) -> list[dict]:
    """Append new sources, preserving first-seen order and dropping repeats."""
    if not isinstance(incoming, list):
        return collected

    seen = {_source_key(source) for source in collected}

    for source in incoming:
        if not isinstance(source, dict):
            continue
        key = _source_key(source)
        if key in seen:
            continue
        seen.add(key)
        collected.append(source)

    return collected

    
_session_locks: dict[str, asyncio.Lock] = {}
def get_session_lock(session_id: str) -> asyncio.Lock:
    """
    Return the lock associated with one conversation.

    This coordinates requests within one backend process.
    """
    lock = _session_locks.get(session_id)

    if lock is None:
        lock = asyncio.Lock()
        _session_locks[session_id] = lock

    return lock
