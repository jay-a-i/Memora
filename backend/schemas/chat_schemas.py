from datetime import datetime
from enum import Enum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from core import settings


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"


class ChatMessageInputSchema(BaseModel):
    role: MessageRole
    content: str = Field(max_length=20_000)


class ChatSourceSchema(BaseModel):
    """One retrieval source attached to an assistant answer.

    The same shape is streamed live and replayed from storage. `kind` defaults
    to ``document`` so rows written before web sources existed remain readable.
    Internal sources use document/chunk identity; web sources use their real
    URL.
    """

    kind: Literal["document", "web"] = "document"
    label: str
    filename: str | None = None
    document_id: str | None = None
    chunk: int | None = None
    score: float | None = None
    snippet: str | None = None
    title: str | None = None
    url: str | None = None


class ChatMessageSchema(BaseModel):
    role: MessageRole
    content: str
    turn_id: str
    sources: list[ChatSourceSchema] | None = None

    model_config = ConfigDict(from_attributes=True)


class ChatRequestSchema(BaseModel):
    session_id: str
    messages: list[ChatMessageInputSchema] = Field(
        min_length=1, max_length=settings.CHAT_MAX_MESSAGES
    )

    turn_id: str = Field(
        ...,
        min_length=1,
        max_length=64,
        description=("Stable ID for one logical user turn. Reuse it when retrying that turn."),
    )


class ChatSessionCreateSchema(BaseModel):
    title: str | None = Field(default="New Chat", max_length=255)


class ChatSessionUpdateSchema(BaseModel):
    title: str = Field(max_length=255)


class ChatSessionResponseSchema(BaseModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ChatHistoryResponseSchema(BaseModel):
    session_id: UUID
    messages: list[ChatMessageSchema]
    next_before_seq: int | None = None
