"""Agent package.

The prompt and state types are lightweight and safe to import everywhere. The
graph and checkpointer pull in LangChain, LangGraph and the tool stack, so they
are loaded lazily through ``__getattr__``. This keeps package initialization
predictable and avoids importing heavyweight modules for callers that only need
``AgentContext``.
"""

from .prompts import AGENT_SYSTEM_PROMPT
from .state import AgentContext, AgentState

__all__ = [
    "AGENT_SYSTEM_PROMPT",
    "AgentContext",
    "AgentState",
    "checkpointer_manager",
    "get_graph",
    "psycopg_dsn",
]


def __getattr__(name: str):
    if name == "get_graph":
        from ._loop import get_graph

        return get_graph

    if name in {"checkpointer_manager", "psycopg_dsn"}:
        from .checkpointer import checkpointer_manager, psycopg_dsn

        return {
            "checkpointer_manager": checkpointer_manager,
            "psycopg_dsn": psycopg_dsn,
        }[name]

    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
