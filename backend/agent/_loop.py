import json
import logging

from langchain_core.messages import SystemMessage, ToolMessage, trim_messages
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.exc import SQLAlchemyError

from core import client_message, settings
from tools import TOOLS_MAP, build_sources, is_envelope, tool_schemas
from tools.results import NO_MATCHES, NOT_FOUND, empty, error as tool_error, ok

from .output_guard import sanitize_tool_output
from .prompts import AGENT_SYSTEM_PROMPT
from .state import AgentContext, AgentState

logger = logging.getLogger(__name__)

llm = ChatOpenAI(
    model=settings.LLM,
    base_url="https://openrouter.ai/api/v1",
    api_key=settings.OPENROUTER_API_KEY,
    streaming=True,
).bind_tools(
    tools=tool_schemas,
    tool_choice=settings.TOOL_CHOICE,
    parallel_tool_calls=settings.PARALLEL_TOOL_CALL,
)

_TOOL_LABELS = {
    "hybrid_search": "Searching your documents…",
    "doc_inspector": "Inspecting a document…",
    "web_search": "Searching the web…",
    "metadata_filter": "Checking your documents…",
}

_TOOL_ERROR_MESSAGES = {
    "hybrid_search": "The document search could not be completed.",
    "doc_inspector": "The document could not be inspected.",
    "metadata_filter": "The document list could not be retrieved.",
    "web_search": "The web search could not be completed.",
}


def get_llm():
    """
    Returns the bound chat model.

    Kept as a factory so tests and scripts can substitute a stub model without
    re-running module import, which would otherwise require live API keys.
    """
    return llm


def _content_as_text(content: object) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


def _session_of(runtime: Runtime | None):
    """Pulls the request's DB session out of the (unserialized) run context."""
    if runtime is None:
        return None
    context = getattr(runtime, "context", None)
    if isinstance(context, AgentContext):
        return context.db_session
    if isinstance(context, dict):
        return context.get("db_session")
    return getattr(context, "db_session", None)


def _user_id_of(runtime: Runtime | None):
    """Pulls out the request's user_id out of the (unserialized) run context"""
    if runtime is None:
        return None
    context = getattr(runtime, "context", None)
    if isinstance(context, AgentContext):
        return context.user_id
    if isinstance(context, dict):
        return context.get("user_id")
    return getattr(context, "user_id", None)


def _normalise_tool_result(tool_name: str, raw_result: object) -> dict:
    """Accept the structured envelope, and tolerate a legacy tool payload."""
    if is_envelope(raw_result):
        return raw_result

    if isinstance(raw_result, dict):
        if "error" in raw_result:
            return tool_error(tool_name, message=str(raw_result["error"]))
        if "note" in raw_result:
            return empty(tool_name, reason=NO_MATCHES, message=str(raw_result["note"]))
        if "warning" in raw_result:
            return empty(tool_name, reason=NOT_FOUND, message=str(raw_result["warning"]))
        if isinstance(raw_result.get("results"), list):
            return ok(
                tool_name,
                summary=f"Found {len(raw_result['results'])} result(s).",
                data=raw_result["results"],
            )
        return ok(tool_name, summary="The tool completed.", data=raw_result)

    if isinstance(raw_result, list):
        if raw_result and all(
            isinstance(item, dict) and "error" in item for item in raw_result
        ):
            return tool_error(tool_name, message=str(raw_result[0]["error"]))
        if raw_result and all(
            isinstance(item, dict) and ("note" in item or "warning" in item)
            for item in raw_result
        ):
            item = raw_result[0]
            reason = NOT_FOUND if "warning" in item else NO_MATCHES
            return empty(tool_name, reason=reason, message=str(item.get("warning") or item.get("note")))
        return ok(
            tool_name,
            summary=f"Found {len(raw_result)} result(s).",
            data=raw_result,
        )

    return ok(tool_name, summary="The tool completed.", data=raw_result)


def _safe_tool_error(tool_name: str, exc: BaseException) -> str:
    """A client-safe failure sentence; the traceback stays in the log."""
    base = _TOOL_ERROR_MESSAGES.get(tool_name, "The tool could not be completed.")
    detail = client_message(exc)
    # client_message collapses unknown failures to a generic sentence. Only
    # append a detail that is actually informative and safe.
    if detail and not detail.startswith("An internal error occurred"):
        return f"{base} {detail}"
    return base


async def llm_node(state: AgentState, runtime: Runtime):
    """
    The core LLM node.
    This node passes the current state (conversation history + tool outputs) to the LLM.
    """

    messages = [
        SystemMessage(content=AGENT_SYSTEM_PROMPT),
        *list(state["messages"]),
    ]

    _messages = trim_messages(
        messages,
        max_tokens=settings.MAX_CONTEXT_TOKENS,
        token_counter="approximate",
        strategy="last",
        start_on="human",
        include_system=True,
    )

    response = await llm.ainvoke(_messages)

    # A non-streaming caller (scripts, tests, checkpoint recovery) must never
    # receive a raw tool payload as the final answer. The streaming endpoint
    # applies the same guard to tokens before they reach the browser.
    if not getattr(response, "tool_calls", None):
        text = _content_as_text(response.content)
        cleaned = sanitize_tool_output(text)
        if cleaned != text:
            response = response.model_copy(update={"content": cleaned})

    return {
        "messages": [response],
    }


def decision(state: AgentState):
    """
    This function is the conditional edge
    that dicides whether to perform tool call or llm call.
    """

    last_message = state["messages"][-1]
    wants_tools = bool(getattr(last_message, "tool_calls", None))
    if not wants_tools:
        return END

    return "tools"


async def tool_executor(state: AgentState, runtime: Runtime):
    """
    A custom node to execute tools requested by the LLM.

    The executor is the single owner of failure handling for a tool call: it
    rolls the request session back once, converts the failure into an explicit
    error envelope, and emits a terminal tool event. Tools therefore let
    database errors propagate instead of swallowing them.
    """

    messages = state["messages"]
    last_message = messages[-1]
    tool_responses = []
    db_session = _session_of(runtime)
    user_id = _user_id_of(runtime)

    writer = runtime.stream_writer

    tool_calls = getattr(last_message, "tool_calls", None) or []
    for tool_call in tool_calls:
        tool_name = tool_call["name"]
        tool_args = dict(tool_call.get("args") or {})
        tool_call_id = tool_call.get("id") or f"call_{tool_name}"
        label = _TOOL_LABELS.get(tool_name, tool_name.replace("_", " ").capitalize())

        # The model must never be able to choose the identity or session used
        # by a tool. Reserved arguments are supplied by the executor only.
        tool_args.pop("db_session", None)
        tool_args.pop("user_id", None)

        writer(
            {
                "type": "tool_start",
                "name": tool_name,
                "call_id": tool_call_id,
                "status": label,
                "label": label,
            }
        )

        envelope: dict

        try:
            if user_id is None:
                logger.error("Tool %s called without a user context", tool_name)
                envelope = tool_error(
                    tool_name,
                    message="The tool could not run because the user context was missing.",
                )
            else:
                tool_function = TOOLS_MAP.get(tool_name)

                if not tool_function:
                    raise ValueError(f"Tool {tool_name} not found in registry.")

                raw_result = await tool_function(
                    **tool_args,
                    db_session=db_session,
                    user_id=user_id,
                )
                envelope = _normalise_tool_result(tool_name, raw_result)

        except Exception as e:
            logger.exception("Tool %s failed", tool_name)

            if db_session is not None:
                try:
                    await db_session.rollback()
                except SQLAlchemyError:
                    logger.warning(
                        "Could not roll back after tool failure",
                        exc_info=True,
                    )

            envelope = tool_error(tool_name, message=_safe_tool_error(tool_name, e))

        try:
            sources = build_sources(
                tool_name,
                envelope,
                document_id=tool_args.get("document_id"),
            )
        except Exception:
            # A citation-shaping bug must not fail the answer itself.
            logger.exception("Could not build sources for tool %s", tool_name)
            sources = []

        if sources:
            writer({"type": "sources", "sources": sources})

        formatted_result = json.dumps(envelope, default=str)

        tool_responses.append(
            ToolMessage(
                content=formatted_result,
                tool_call_id=tool_call_id,
                name=tool_name,
            )
        )

        writer(
            {
                "type": "tool_end",
                "name": tool_name,
                "call_id": tool_call_id,
                "status": envelope.get("status", "error"),
            }
        )

    return {
        "messages": tool_responses,
    }


""" Below is the Core Agentic Loop """
workflow = StateGraph(AgentState, context_schema=AgentContext)

workflow.add_node("agent", llm_node)
workflow.add_node("tools", tool_executor)

# Adding Edges.
workflow.add_edge(START, "agent")

# Routing based on the LLM's output.
workflow.add_conditional_edges("agent", decision, {"tools": "tools", END: END})
workflow.add_edge("tools", "agent")

"""
    Compiled without a checkpointer here on purpose. The saver owns a connection
    pool that must be opened by the application's lifespan and closed at shutdown,
    and this module is imported by scripts and tests that never start the app.
    The lifespan compiles the checkpointed graph and stores it on `app.state`;
    this remains the stateless fallback for anything running outside the app.
"""
graph = workflow.compile()


def get_graph(checkpointer=None):
    """
    Returns the graph to run, checkpointed when a saver is supplied.

    Kept as a function so the saver is bound at request time instead of import
    time. With no saver this returns the stateless graph, which behaves exactly
    as the app did before persistence existed.
    """
    if checkpointer is None:
        logger.critical("Using Statelese Graph")
        return graph
    return workflow.compile(checkpointer=checkpointer)
