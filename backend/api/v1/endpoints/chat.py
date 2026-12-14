import asyncio
import json
import logging
import uuid
from pathlib import Path
from collections.abc import AsyncGenerator
from contextlib import aclosing
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse, StreamingResponse
from langchain_core.messages import (
    AIMessage,
    HumanMessage,
    RemoveMessage,
)
from langgraph.errors import GraphRecursionError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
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
from core import GRAPH_RECURSION_LIMIT, log_and_client_message, settings
from db import AsyncSessionLocal, ChatSession, User, get_db
from schemas import (
    ChatHistoryResponseSchema,
    ChatMessageSchema,
    ChatRequestSchema,
    ChatSessionCreateSchema,
    ChatSessionResponseSchema,
    ChatSessionUpdateSchema,
    MessageRole,
)
from services.credits import credits_as_text, ensure_account, get_balance, settle_usage
from services.metering import UsageMeter
from services.run_limits import run_limiter

logger = logging.getLogger(__name__)

router = APIRouter()

# Strong references to settlements that outlive a cancelled stream. asyncio
# only keeps weak references to tasks, so a fire-and-forget settle could be
# garbage collected before it writes the ledger row.
_background_settles: set[asyncio.Task] = set()

# Settlement is retried on database/connection errors only: the ref is
# idempotent in the ledger, so a retry after a partial failure cannot
# double-charge. Delays are kept short because the answer is already with
# the client; anything still unsettled after the last attempt is logged to
# UNSETTLED_LOG_PATH for scripts/replay_unsettled.py instead of being lost.
_SETTLE_MAX_ATTEMPTS = 3
_SETTLE_RETRY_DELAYS = (0.2, 0.6)


def _is_retryable_settle_error(exc: BaseException) -> bool:
    return isinstance(exc, (SQLAlchemyError, OSError))


def _append_unsettled_log(
    *,
    user_id: uuid.UUID,
    units: int,
    ref: str,
    meta: dict[str, Any],
) -> None:
    """Record one unsettled charge for later replay. Never raises."""
    try:
        path = Path(settings.UNSETTLED_LOG_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "user_id": str(user_id),
            "units": units,
            "ref": ref,
            "meta": meta,
            "ts": datetime.now(UTC).isoformat(),
        }
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")
    except Exception:
        logger.exception("Failed to write the unsettled-usage log for run %s", ref)


async def _settle_in_new_session(
    *,
    user_id: uuid.UUID,
    units: int,
    ref: str,
    meta: dict[str, Any],
) -> tuple[int, int]:
    """Settle with a fresh session and return (charged units, balance units).

    The request's session is still open while the SSE response streams and a
    client disconnect may cancel its scope, so settlement never reuses it.
    Database/connection failures are retried with the same ref; when every
    attempt fails the charge is appended to the unsettled-usage log and the
    error propagates to the shielded settler's caller.
    """
    attempts = 0
    try:
        while True:
            attempts += 1
            try:
                async with AsyncSessionLocal() as settle_db:
                    charged = 0
                    # A waived (empty-answer) settle carries units=0 plus a
                    # waived marker in meta; it still writes its audit row.
                    write_zero_row = (meta or {}).get("waived") == "empty_answer"
                    if units > 0 or write_zero_row:
                        charged = await settle_usage(
                            settle_db,
                            user_id,
                            units,
                            ref,
                            meta,
                            write_zero_row=write_zero_row,
                        )
                    balance = await get_balance(settle_db, user_id)
                return charged, balance
            except Exception as exc:
                if attempts >= _SETTLE_MAX_ATTEMPTS or not _is_retryable_settle_error(exc):
                    raise
                await asyncio.sleep(_SETTLE_RETRY_DELAYS[attempts - 1])
    except Exception:
        # Losing a charge is a billing incident; losing the answer is not. The
        # stream must never change because this background write failed, but
        # the charge is now durable in the unsettled log for replay.
        _append_unsettled_log(user_id=user_id, units=units, ref=ref, meta=meta)
        logger.error(
            "Failed to settle credits for run %s (%s units) after %s attempt(s)",
            ref,
            units,
            attempts,
            exc_info=True,
        )
        raise


async def wait_for_pending_settles(timeout: float) -> None:
    """Let in-flight shielded settlements finish before the engine closes.

    Called from lifespan shutdown with the ingestion shutdown timeout: a
    settle still running at the deadline is abandoned (its task keeps the
    strong reference until it ends or the process exits) and stays visible
    in the unsettled log path documented for replay.
    """
    pending = [task for task in list(_background_settles) if not task.done()]
    if not pending:
        return
    try:
        await asyncio.wait_for(
            asyncio.gather(*pending, return_exceptions=True),
            timeout=timeout,
        )
    except TimeoutError:
        logger.warning(
            "Timed out after %ss waiting for %d pending settlement(s)",
            timeout,
            len(pending),
        )


def _retrieve_settle_result(task: asyncio.Task) -> None:
    _background_settles.discard(task)
    if not task.cancelled():
        # Retrieve the exception so a cancelled waiter never leaves an
        # "exception was never retrieved" warning in the log.
        task.exception()


async def _settle_shielded(
    *,
    user_id: uuid.UUID,
    units: int,
    ref: str,
    meta: dict[str, Any],
) -> tuple[int, int]:
    task = asyncio.create_task(
        _settle_in_new_session(user_id=user_id, units=units, ref=ref, meta=meta)
    )
    _background_settles.add(task)
    task.add_done_callback(_retrieve_settle_result)
    # shield() protects the task from cancellation of this waiter. A client
    # disconnect therefore cannot abort the database write it started.
    return await asyncio.shield(task)


def _usage_payload(charged_units: int, balance_units: int) -> dict[str, str]:
    return {
        "credits_charged": credits_as_text(charged_units),
        "balance": credits_as_text(balance_units),
    }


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
    run_slot_acquired = False
    reserved_units_for_run = 0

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

        config = {
            "configurable": {"thread_id": thread_id_for(session_uuid)},
            "recursion_limit": GRAPH_RECURSION_LIMIT,
        }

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

        run_context = AgentContext(
            db_session=db_session,
            user_id=current_user.id,
            meter=UsageMeter(),
        )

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
        claim_new_turn = False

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

            # Claiming is deferred until the credit gate below has passed, so
            # a 402/429 rejection never leaves an unfinished turn behind.
            claim_new_turn = True

            graph_input = {
                "messages": [
                    HumanMessage(
                        content=user_msg,
                        id=payload.turn_id,
                    )
                ]
            }

        # A replay makes no model calls and is allowed even at zero balance.
        # Anything that will run the graph needs enough credit to start and a
        # free per-user run slot before streaming begins. The run also
        # reserves its budget (capped at what is actually available after
        # other runs' reservations) so concurrent runs cannot both spend the
        # same balance; the reservation is released with the run slot below.
        if replay_answer is None:
            await ensure_account(db_session, current_user.id)
            balance = await get_balance(db_session, current_user.id)
            available = balance - run_limiter.reserved_for(current_user.id)

            if available < settings.MIN_CREDIT_UNITS_TO_START:
                return JSONResponse(
                    status_code=status.HTTP_402_PAYMENT_REQUIRED,
                    content={
                        "detail": "Insufficient credits",
                        "balance": credits_as_text(balance),
                        "balance_units": balance,
                        "available_units": available,
                    },
                )

            if not run_limiter.try_acquire(current_user.id):
                return JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={
                        "detail": (
                            "Too many chat runs are already active for this account. "
                            "Wait for one to finish and try again."
                        )
                    },
                )

            run_slot_acquired = True
            reserved_units_for_run = min(settings.MAX_TURN_CREDIT_UNITS, available)
            run_limiter.reserve(current_user.id, reserved_units_for_run)
            run_context.meter.budget_units = reserved_units_for_run

            # Claim last: a 402 or 429 rejection above must not leave an
            # unfinished turn behind. A 409 here releases the slot in the
            # endpoint's outer finally.
            if claim_new_turn:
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

        # All pre-stream reads and writes are done. End the transaction now so
        # the request's pooled PostgreSQL connection is not held for the whole
        # SSE response (which can last minutes). Tools check the session out
        # again for their own short transactions while streaming.
        await db_session.commit()

        async def sse_generator() -> AsyncGenerator[str, None]:
            nonlocal reserved_units_for_run
            current_parts: list[str] = []
            collected_sources: list[dict] = (
                list(checkpoint_sources) if resume_existing_run else []
            )
            output_filter = ToolOutputStreamFilter()
            meter = run_context.meter
            run_id = uuid.uuid4()
            settlement: tuple[int, int] | None = None
            settle_done = False
            # Set on the empty-answer path: that run is waived (see
            # settle_once) because the client is told to retry the same
            # turn_id, and charging both attempts would bill one logical
            # turn twice.
            empty_answer = False

            async def settle_once() -> tuple[int, int] | None:
                """Settle this run once, on success or on any failure path."""
                nonlocal settlement, settle_done
                if settle_done:
                    return settlement
                settle_done = True

                if meter is not None:
                    # If a model call was in flight when the stream ended, its
                    # tokens are unknown; charge the documented estimate.
                    meter.finalize_interrupted(settings.LLM)

                units = 0
                if replay_answer is None and meter is not None:
                    units = meter.total_units

                meta: dict[str, Any] = (
                    {"usage": meter.breakdown()} if meter is not None else {}
                )
                if empty_answer:
                    # Waived: settle zero units but keep the usage breakdown
                    # in one audit row so the attempt stays reconcilable.
                    units = 0
                    meta = {"waived": "empty_answer", **meta}

                try:
                    settlement = await _settle_shielded(
                        user_id=current_user.id,
                        units=units,
                        ref=f"{session_uuid}:{payload.turn_id}:{run_id}",
                        meta=meta,
                    )
                except Exception:
                    # Already logged at ERROR with the run id and units by the
                    # settlement task. Never turn a billing failure into a
                    # changed stream result.
                    settlement = None
                return settlement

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

                    settled = await settle_once()
                    done_event: dict[str, Any] = {
                        "type": "done",
                        "session_id": str(session_uuid),
                    }
                    if settled is not None:
                        done_event["usage"] = _usage_payload(*settled)
                    yield _sse(done_event)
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

                            if event_type == "notice":
                                # Generated after the model's streamed chunks
                                # (for example, the output-length cut-off).
                                # It is part of the final answer but not part
                                # of the model's metered output.
                                message = item.get("message")
                                if isinstance(message, str) and message:
                                    current_parts.append(message)
                                    yield _sse(
                                        {"type": "chunk", "content": message}
                                    )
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
                                if meter is not None:
                                    meter.add_streamed_text(filtered)
                                current_parts.append(filtered)
                                yield _sse({"type": "chunk", "content": filtered})

                    tail = output_filter.flush()
                    if tail:
                        if meter is not None:
                            meter.add_streamed_text(tail)
                        current_parts.append(tail)
                        yield _sse({"type": "chunk", "content": tail})

                    answer = sanitize_tool_output("".join(current_parts))

                    if not answer.strip():
                        empty_answer = True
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

                    settled = await settle_once()
                    done_event = {
                        "type": "done",
                        "session_id": str(session_uuid),
                    }
                    if settled is not None:
                        done_event["usage"] = _usage_payload(*settled)
                    yield _sse(done_event)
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
                try:
                    # The outermost finally is the guarantee: success, empty
                    # answer, GraphRecursionError, provider error and client
                    # cancellation all settle here. On the success paths
                    # settle_once() already ran, so this is a no-op.
                    await settle_once()
                finally:
                    session_lock.release()
                    if run_slot_acquired:
                        run_limiter.release(current_user.id)
                    if reserved_units_for_run:
                        run_limiter.release_reservation(
                            current_user.id, reserved_units_for_run
                        )
                        reserved_units_for_run = 0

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
            if run_slot_acquired:
                run_limiter.release(current_user.id)
            if reserved_units_for_run:
                run_limiter.release_reservation(current_user.id, reserved_units_for_run)
                reserved_units_for_run = 0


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
