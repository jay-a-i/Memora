import asyncio
import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    RemoveMessage,
)
from langgraph.errors import GraphRecursionError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from tools import ToolOutputStreamFilter, sanitize_tool_output
from agent.state import AgentContext
from api.v1.dependencies import (
    _claim_user_turn,
    _find_oldest_unfinished_user_turn,
    _find_turn_message,
    _load_history_page,
    _store_assistant_turn,
    enforce_chat_rate_limit,
    get_current_user,
    get_verified_user,
)
from api.v1.utils import (
    _checkpoint_answer_for_turn,
    _checkpoint_sources_for_turn,
    _content_as_text,
    _merge_sources,
    _sse,
    get_session_lock,
    thread_id_for,
)
from core import log_and_client_message, settings
from db import ChatSession, User, get_db
from schemas import (
    ChatHistoryResponseSchema,
    ChatMessageSchema,
    ChatRequestSchema,
    ChatSessionCreateSchema,
    ChatSessionResponseSchema,
    ChatSessionUpdateSchema,
    MessageRole,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post(
    "/stream",
    summary="Stream an agentic RAG answer over SSE",
)
async def chat_stream(
    payload: ChatRequestSchema,
    request: Request,
    current_user: User = Depends(enforce_chat_rate_limit),
    db_session: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """
    Streams the agent's response chunk-by-chunk using Server-Sent Events (SSE).

    The agent keeps its own memory: with the Postgres checkpointer enabled,
    LangGraph restores this conversation's saved state -- prior messages, tool
    calls and their results -- and resumes from it, so only the new question is
    sent.
    """
    try:
        session_uuid = uuid.UUID(str(payload.session_id))
    except (ValueError, AttributeError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"'{payload.session_id}' is not a valid session UUID.",
        )

    session_lock = get_session_lock(str(session_uuid))
    await session_lock.acquire()

    lock_transferred_to_stream = False

    try:
        if not payload.messages or not payload.messages[-1].content.strip():
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The messages input cannot be empty",
            )

        if payload.messages[-1].role != MessageRole.USER:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="The final message must have the user role.",
            )

        user_msg = payload.messages[-1].content

        result = await db_session.execute(
            select(ChatSession).where(
                ChatSession.id == session_uuid, ChatSession.user_id == current_user.id
            )
        )

        session = result.scalar_one_or_none()

        if session is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Chat session not found."
            )

        graph = getattr(request.app.state, "graph", None)

        if graph is None:
            logger.warning("The Graph is Unvailable.")

            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Please try again later",
            )

        config = {"configurable": {"thread_id": thread_id_for(session_uuid)}, "recursion_limit": 30}

        snapshot = await graph.aget_state(config)
        checkpoint_messages = list(snapshot.values.get("messages", []))
        checkpoint_sources = _checkpoint_sources_for_turn(
            checkpoint_messages,
            payload.turn_id,
        )

        last_checkpointed_user = next(
            (
                message
                for message in reversed(checkpoint_messages)
                if isinstance(message, HumanMessage)
            ),
            None,
        )

        run_context = AgentContext(db_session=db_session, user_id=current_user.id)

        existing_user = await _find_turn_message(
            db_session,
            session_uuid,
            payload.turn_id,
            MessageRole.USER.value,
        )

        existing_assistant = await _find_turn_message(
            db_session,
            session_uuid,
            payload.turn_id,
            MessageRole.ASSISTANT.value,
        )

        pending_turn = await _find_oldest_unfinished_user_turn(
            db_session,
            session_uuid,
        )

        if pending_turn is not None and pending_turn.turn_id != payload.turn_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "A previous conversation turn is unfinished. "
                    "Retry that turn before submitting a new question."
                ),
            )

        graph_input = None
        resume_existing_run = False
        replay_answer: str | None = None
        replay_sources: list[dict] = []

        if existing_user is not None:
            # Reusing a turn ID with different content is invalid.
            if existing_user.content != user_msg:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This turn ID has already been used for different content.",
                )

            if existing_assistant is not None:
                # The turn completed previously. Replay the saved answer.
                replay_answer = existing_assistant.content
                replay_sources = existing_assistant.sources or []

            elif snapshot.next:
                # There is unfinished graph work. Resume only if it belongs
                # to the same logical user turn.
                if last_checkpointed_user is None or last_checkpointed_user.id != payload.turn_id:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail=(
                            "Another turn is unfinished. Resume that turn "
                            "before submitting a different question."
                        ),
                    )

                resume_existing_run = True

            else:
                # Recover the case where LangGraph checkpointed its final answer,
                # but the application failed before saving it to chat_messages.
                recovered_answer = _checkpoint_answer_for_turn(
                    checkpoint_messages,
                    payload.turn_id,
                )

                if recovered_answer is not None:
                    recovered_answer = sanitize_tool_output(recovered_answer)
                    await _store_assistant_turn(
                        db_session,
                        session_uuid,
                        payload.turn_id,
                        recovered_answer,
                        sources=checkpoint_sources,
                    )
                    await db_session.commit()
                    replay_answer = recovered_answer
                    replay_sources = checkpoint_sources

                elif not any(
                    isinstance(message, HumanMessage) and message.id == payload.turn_id
                    for message in checkpoint_messages
                ):
                    # The SQL turn exists, but the graph never checkpointed its input.
                    graph_input = {
                        "messages": [
                            HumanMessage(
                                content=user_msg,
                                id=payload.turn_id,
                            )
                        ]
                    }

                else:
                    # The user message exists in the checkpoint, but no valid
                    # assistant answer was found. Check whether the graph ended
                    # with an empty assistant response.

                    turn_index = next(
                        (
                            index
                            for index, message in enumerate(checkpoint_messages)
                            if isinstance(message, HumanMessage) and message.id == payload.turn_id
                        ),
                        None,
                    )

                    turn_messages = (
                        checkpoint_messages[turn_index + 1 :] if turn_index is not None else []
                    )

                    last_assistant_message = next(
                        (
                            message
                            for message in reversed(turn_messages)
                            if isinstance(message, AIMessage)
                        ),
                        None,
                    )

                    if (
                        last_assistant_message is not None
                        and not last_assistant_message.tool_calls
                        and not _content_as_text(last_assistant_message.content).strip()
                    ):
                        # Remove the empty AI response from the checkpoint.
                        await graph.aupdate_state(
                            config,
                            {"messages": [RemoveMessage(id=last_assistant_message.id)]},
                        )

                        # Re-run the same logical turn. Reuse the original HumanMessage ID
                        # so add_messages replaces it instead of appending a duplicate.
                        graph_input = {
                            "messages": [
                                HumanMessage(
                                    content=user_msg,
                                    id=payload.turn_id,
                                )
                            ]
                        }

                    else:
                        raise HTTPException(
                            status_code=status.HTTP_409_CONFLICT,
                            detail=(
                                "The turn is in an inconsistent state. "
                                "Do not append another copy of the question."
                            ),
                        )

        else:
            # New logical turn. Never append a new question to an unfinished run.
            if snapshot.next:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        "A previous graph execution is unfinished. "
                        "Retry that turn before submitting a new question."
                    ),
                )

            is_new_turn = await _claim_user_turn(
                db_session,
                session_uuid,
                payload.turn_id,
                user_msg,
            )

            if not is_new_turn:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="This turn has already been submitted.",
                )

            graph_input = {
                "messages": [
                    HumanMessage(
                        content=user_msg,
                        id=payload.turn_id,
                    )
                ]
            }

        # All pre-stream reads and writes are done. End the transaction now so
        # the request's pooled PostgreSQL connection is not held for the whole
        # SSE response (which can last minutes). Tools check the session out
        # again for their own short transactions while streaming.
        await db_session.commit()

        async def sse_generator() -> AsyncGenerator[str, None]:
            current_parts: list[str] = []
            collected_sources: list[dict] = (
                list(checkpoint_sources) if resume_existing_run else []
            )
            output_filter = ToolOutputStreamFilter()

            try:
                if replay_answer is not None:
                    # Replayed answers carry the sources saved with them, so a
                    # retry of a completed turn shows the same citations as the
                    # original response.
                    if replay_sources:
                        yield _sse(
                            {
                                "type": "sources",
                                "sources": replay_sources,
                            }
                        )

                    replay_text = sanitize_tool_output(replay_answer)
                    if replay_text:
                        yield _sse(
                            {
                                "type": "chunk",
                                "content": replay_text,
                            }
                        )

                    yield _sse(
                        {
                            "type": "done",
                            "session_id": str(session_uuid),
                        }
                    )
                    yield "data: [DONE]\n\n"
                    return

                if resume_existing_run and collected_sources:
                    # The graph resumes after the tool call, so it will not
                    # re-emit the sources from the earlier attempt. Replay the
                    # checkpointed citations before the new tokens arrive.
                    yield _sse({"type": "sources", "sources": collected_sources})

                stream_input = None if resume_existing_run else graph_input

                # The graph runs in its own task. Timing out a direct
                # ``__anext__`` call would cancel the pending graph step, so
                # keep-alive timeouts must only ever cancel a queue read.
                event_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue(maxsize=1)

                async def produce_events() -> None:
                    try:
                        async with aclosing(
                            graph.astream(
                                stream_input,
                                config=config,
                                context=run_context,
                                stream_mode=["messages", "custom"],
                            )
                        ) as graph_stream:
                            async for mode, item in graph_stream:
                                await event_queue.put(("event", (mode, item)))
                        await event_queue.put(("end", None))
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # Deliver the failure through the queue so the consumer
                        # uses the existing GraphRecursionError/Exception paths.
                        await event_queue.put(("error", exc))

                producer = asyncio.create_task(produce_events())
                try:
                    while True:
                        try:
                            kind, value = await asyncio.wait_for(
                                event_queue.get(),
                                timeout=settings.SSE_KEEPALIVE_SECONDS,
                            )
                        except TimeoutError:
                            # Comment frames reset the frontend watchdog and
                            # proxy idle timers without dispatching an event.
                            yield ": keep-alive\n\n"
                            continue

                        if kind == "end":
                            break
                        if kind == "error":
                            raise value

                        mode, item = value
                        if mode == "custom":
                            if not isinstance(item, dict):
                                continue
                            event_type = item.get("type")

                            if event_type in {"tool_start", "tool_end"}:
                                # The final answer is the segment after the
                                # last tool boundary. Discard any buffered
                                # pre-tool text and its filter state together.
                                current_parts = []
                                output_filter.reset()
                                yield _sse(item)
                                continue

                            if event_type == "sources":
                                # Accumulate across searches in one turn; emit
                                # the merged list so live and stored sources
                                # match exactly.
                                merged = _merge_sources(
                                    collected_sources,
                                    item.get("sources"),
                                )
                                yield _sse({**item, "sources": merged})
                                continue

                            continue

                        if mode != "messages":
                            continue

                        chunk = item[0] if isinstance(item, tuple) else item
                        content = getattr(chunk, "content", None)
                        text = ""
                        if isinstance(content, str):
                            text = content
                        elif isinstance(content, list):
                            text = "".join(
                                part.get("text", "") for part in content if isinstance(part, dict)
                            )

                        if text:
                            filtered = output_filter.feed(text)
                            if filtered:
                                current_parts.append(filtered)
                                yield _sse({"type": "chunk", "content": filtered})

                    tail = output_filter.flush()
                    if tail:
                        current_parts.append(tail)
                        yield _sse({"type": "chunk", "content": tail})

                    answer = sanitize_tool_output("".join(current_parts))

                    if not answer.strip():
                        await db_session.rollback()

                        yield _sse(
                            {
                                "type": "error",
                                "message": (
                                    "The agent returned an empty response. "
                                    "Retry this turn using the same turn_id."
                                ),
                            }
                        )
                        yield "data: [DONE]\n\n"
                        return

                    await _store_assistant_turn(
                        db_session,
                        session_uuid,
                        payload.turn_id,
                        answer,
                        sources=collected_sources,
                    )

                    session.updated_at = datetime.now(UTC)
                    await db_session.commit()

                    yield _sse(
                        {
                            "type": "done",
                            "session_id": str(session_uuid),
                        }
                    )
                    yield "data: [DONE]\n\n"

                finally:
                    # Cancel and await the producer on every exit path,
                    # including client disconnect and a consumer-side error.
                    producer.cancel()
                    await asyncio.gather(producer, return_exceptions=True)

            except asyncio.CancelledError:
                # The client disconnected or execution was cancelled.
                await db_session.rollback()

                logger.info(
                    "Chat stream cancelled for session %s, turn %s",
                    session_uuid,
                    payload.turn_id,
                )
                raise

            except GraphRecursionError:
                await db_session.rollback()

                yield _sse(
                    {
                        "type": "error",
                        "message": (
                            "The agent reached its execution-step limit. "
                            "Retry this turn to resume the unfinished execution."
                        ),
                    }
                )

                yield "data: [DONE]\n\n"

            except Exception as e:
                await db_session.rollback()
                yield _sse(
                    {"type": "error", "message": log_and_client_message(e, "Chat stream failed")}
                )
                yield "data: [DONE]\n\n"

            finally:
                session_lock.release()

        response = StreamingResponse(
            sse_generator(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

        lock_transferred_to_stream = True
        return response

    finally:
        if not lock_transferred_to_stream:
            session_lock.release()


@router.post(
    "/sessions",
    response_model=ChatSessionResponseSchema,
    status_code=status.HTTP_201_CREATED,
    summary="Create a chat session",
)
async def create_session(
    payload: ChatSessionCreateSchema,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_verified_user),
) -> ChatSession:
    """Starts a new conversation and returns its generated id."""
    session = ChatSession(
        user_id=current_user.id,
        title=payload.title or "New Chat",
    )
    db.add(session)
    await db.commit()
    await db.refresh(session)
    return session


@router.patch(
    "/sessions/{session_id}",
    response_model=ChatSessionResponseSchema,
    status_code=status.HTTP_200_OK,
    summary="Rename a chat session",
)
async def rename_session(
    session_id: uuid.UUID,
    payload: ChatSessionUpdateSchema,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ChatSession:
    """Renames a chat session."""
    result = await db.execute(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        )
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Chat session {session_id} not found.",
        )

    session.title = payload.title
    session.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(session)
    return session


@router.get(
    "/sessions",
    response_model=list[ChatSessionResponseSchema],
    summary="List chat sessions",
)
async def list_sessions(
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Returns sessions, most recently active first."""
    page_limit, page_offset = max(1, min(limit, 100)), max(offset, 0)
    result = await db.execute(
        select(ChatSession)
        .where(ChatSession.user_id == current_user.id)
        .order_by(ChatSession.updated_at.desc())
        .limit(page_limit)
        .offset(page_offset)
    )
    return list(result.scalars().all())


@router.get(
    "/sessions/{session_id}",
    response_model=ChatHistoryResponseSchema,
    summary="Fetch a page of session history",
)
async def get_session_history(
    session_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    limit: int = Query(default=50, ge=1, le=100),
    before_seq: int | None = Query(default=None, ge=1),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(
        select(ChatSession).where(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        )
    )

    if result.scalar_one_or_none() is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Chat session not found.",
        )

    messages, next_cursor = await _load_history_page(
        db,
        session_id,
        limit,
        before_seq,
    )

    return ChatHistoryResponseSchema(
        session_id=session_id,
        messages=[
            ChatMessageSchema(
                role=m.role,
                content=m.content,
                turn_id=m.turn_id,
                sources=m.sources,
            )
            for m in messages
        ],
        next_before_seq=next_cursor,
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a chat session",
)
async def delete_session(
    session_id: uuid.UUID,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Deletes a session; its messages cascade."""

    lock = get_session_lock(str(session_id))

    async with lock:
        result = await db.execute(
            select(ChatSession).where(
                ChatSession.id == session_id, ChatSession.user_id == current_user.id
            )
        )

        session = result.scalar_one_or_none()

        if not session:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Chat session {session_id} not found.",
            )

        checkpointer = request.app.state.checkpointer
        await checkpointer.adelete_thread(thread_id_for(session_id))

        await db.delete(session)
        await db.commit()
