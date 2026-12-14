from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, TypedDict
from uuid import UUID

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from sqlalchemy.ext.asyncio import AsyncSession

from services.metering import UsageMeter


@dataclass
class AgentContext:
    """
    Per-run resources that must never be written to the checkpoint.

    The checkpointer serializes the graph state to JSONB and BYTEA, and it also
    copies `config["configurable"]` into the stored checkpoint config. Neither
    an `AsyncSession` nor a `User` is meaningful across processes: the session
    is not serializable, and the user is request-scoped identity data that
    should not be persisted into a checkpoint (and is not guaranteed to
    round-trip through JSONB/BYTEA anyway). Both used to travel in
    `configurable` -- which worked only because no checkpointer existed to
    persist them. Adding one would have turned every save into a failure.

    LangGraph's `context_schema` is the supported channel for this: it is
    available to nodes through `Runtime.context` and is explicitly excluded
    from persistence.
    """

    db_session: AsyncSession | None = None
    user_id: UUID | None = None
    # Records what this turn consumed. Like the session, it is request-scoped
    # and must never be written to the checkpoint.
    meter: UsageMeter | None = None


class AgentState(TypedDict):
    """
    The state of the agent's execution.

    The `add_messages` reducer is what makes the checkpointer useful: it appends
    new messages to the restored history instead of overwriting it, so each
    cycle resumes with everything the earlier cycles saw.
    """

    messages: Annotated[Sequence[BaseMessage], add_messages]
