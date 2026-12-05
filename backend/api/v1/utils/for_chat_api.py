import json
import asyncio
from typing import Any

from langchain_core.messages import (
    HumanMessage, 
    AIMessage,
)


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