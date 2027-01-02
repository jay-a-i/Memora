import json
import logging

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage, trim_messages
from langchain_core.messages.utils import count_tokens_approximately
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from sqlalchemy.exc import SQLAlchemyError

from core import client_message, settings
from services.metering import UsageMeter
from services.pricing import flat_cost_units, llm_cost_units
from tools import (
    _TOOL_ERROR_MESSAGES, _TOOL_LABELS, TOOLS_MAP, 
    build_sources, is_envelope, tool_schemas, 
    NO_MATCHES, NOT_FOUND, empty, error as tool_error, 
    ok, sanitize_tool_output
)
from .prompts import AGENT_SYSTEM_PROMPT
from .state import AgentContext, AgentState

logger = logging.getLogger(__name__)

LENGTH_LIMIT_NOTICE = "\n\n[Response cut off at the configured length limit.]"

# No reasoning/effort controls are sent. They were introduced without a
# documented requirement, are not universal across OpenRouter models, and
# change latency, token usage and request compatibility. A model that supports
# them can be configured deliberately later behind an explicit setting.
#
# OpenRouter provider preferences are opt-in: when configured they are sent as
# the request's ``provider`` object; when empty no provider field is sent.
def _build_chat_model() -> ChatOpenAI:
    kwargs = {
        "model": settings.LLM,
        "base_url": "https://openrouter.ai/api/v1",
        "api_key": settings.OPENROUTER_API_KEY,
        "streaming": True,
        # Usage metadata is only emitted by OpenRouter while streaming. Without
        # this the node has no token counts to meter and must estimate them.
        "stream_usage": True,
        # langchain-openai 1.8.6 accepts ``max_tokens`` here and serializes it
        # as OpenRouter's supported ``max_completion_tokens`` request field.
        "max_tokens": settings.MAX_OUTPUT_TOKENS_PER_CALL,
    }
    if settings.OPENROUTER_PROVIDER_PREFS:
        kwargs["extra_body"] = {
            "provider": settings.OPENROUTER_PROVIDER_PREFS,
        }
    return ChatOpenAI(**kwargs)


llm = _build_chat_model().bind_tools(
    tools=tool_schemas,
    tool_choice=settings.TOOL_CHOICE,
    parallel_tool_calls=settings.PARALLEL_TOOL_CALL,
)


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


def _meter_of(runtime: Runtime | None) -> UsageMeter | None:
    """Pulls the per-turn usage meter out of the run context."""
    if runtime is None:
        return None
    context = getattr(runtime, "context", None)
    if isinstance(context, AgentContext):
        return context.meter
    if isinstance(context, dict):
        return context.get("meter")
    return getattr(context, "meter", None)


def _record_llm_usage(meter: UsageMeter, response: AIMessage, messages: list) -> None:
    """Record real token usage, or a marked estimate when it is missing."""
    usage = getattr(response, "usage_metadata", None) or {}
    input_tokens = int(usage.get("input_tokens") or 0)
    output_tokens = int(usage.get("output_tokens") or 0)

    if input_tokens > 0 or output_tokens > 0:
        meter.add_llm(
            model=settings.LLM,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            units=llm_cost_units(settings.LLM, input_tokens, output_tokens),
        )
        return

    # Cached and reasoning tokens are deliberately billed as normal input and
    # output, matching the conservative policy in the task.
    estimated_input = count_tokens_approximately(messages, tools=tool_schemas)
    estimated_output = count_tokens_approximately(
        [AIMessage(content=_content_as_text(response.content))]
    )
    meter.add_llm(
        model=settings.LLM,
        input_tokens=estimated_input,
        output_tokens=estimated_output,
        units=llm_cost_units(settings.LLM, estimated_input, estimated_output),
        estimated=True,
    )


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

    meter = _meter_of(runtime)

    # Stop before spending more once the turn has reached its budget: the
    # per-run reservation made at the chat gate, or the global turn cap for
    # runs constructed outside the endpoint. The answer is a normal final
    # message, so the graph ends without a tool call.
    budget_units = (
        meter.budget_units
        if meter is not None and meter.budget_units is not None
        else settings.MAX_TURN_CREDIT_UNITS
    )
    if meter is not None and meter.total_units >= budget_units:
        logger.info(
            "Turn credit budget reached (%s >= %s units); skipping the model call",
            meter.total_units,
            budget_units,
        )
        return {
            "messages": [
                AIMessage(
                    content=(
                        "This message reached the usage limit of the credits "
                        "available. Send a shorter follow-up or start a new "
                        "message."
                    )
                )
            ]
        }

    prompt_tokens = count_tokens_approximately(_messages, tools=tool_schemas)
    if meter is not None:
        meter.begin_call(prompt_tokens)

    try:
        response = await llm.ainvoke(_messages)
    except Exception:
        if meter is not None:
            if meter.streamed_chars > 0:
                # The provider failed mid-stream: text reached the user, so
                # settle the same prompt-plus-streamed-text estimate used for
                # a client cancellation rather than making the call free.
                meter.finalize_interrupted(settings.LLM)
            else:
                # No text was streamed and there is no usage metadata. The
                # user received nothing, so do not charge for this call.
                meter.abort_call()
        raise

    if meter is not None:
        _record_llm_usage(meter, response, _messages)

    if not getattr(response, "tool_calls", None):
        text = _content_as_text(response.content)
        cleaned = sanitize_tool_output(text)
        finish_reason = (getattr(response, "response_metadata", None) or {}).get(
            "finish_reason"
        )
        # LangChain concatenates per-chunk finish reasons, so a real stream can
        # report "lengthlength" (and normally "stopstop") rather than one value.
        length_limited = isinstance(finish_reason, str) and finish_reason.startswith(
            "length"
        )

        if length_limited:
            cleaned = (
                f"{cleaned.rstrip()}{LENGTH_LIMIT_NOTICE}"
                if cleaned
                else LENGTH_LIMIT_NOTICE.lstrip()
            )

        if cleaned != text:
            response = response.model_copy(update={"content": cleaned})

        if length_limited:
            writer = getattr(runtime, "stream_writer", None)
            if writer is not None:
                # The notice is generated after the streamed chunks. Send it
                # through a custom event so the endpoint can include it in the
                # live answer and in the stored message.
                writer({"type": "notice", "message": LENGTH_LIMIT_NOTICE})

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
    meter = _meter_of(runtime)

    writer = runtime.stream_writer

    tool_calls = getattr(last_message, "tool_calls", None) or []
    for tool_call in tool_calls:
        tool_name = tool_call["name"]
        tool_args = dict(tool_call.get("args") or {})
        tool_call_id = tool_call.get("id") or f"call_{tool_name}"
        label = _TOOL_LABELS.get(tool_name, tool_name.replace("_", " ").capitalize())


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

        # Tavily charges for the search even when it returns no results, so a
        # legitimate empty envelope is billable; only a failed call is free.
        if tool_name == "web_search" and meter is not None and envelope.get("status") != "error":
            meter.add_flat("web_search", flat_cost_units("web_search"))

        try:
            sources = build_sources(
                tool_name,
                envelope,
                document_id=tool_args.get("document_id"),
            )
        except Exception:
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

    # Tools only read the database. End their transaction before the next LLM
    # call so the request's pooled connection is returned while the model is
    # thinking; otherwise a tool-using chat would pin a connection for the
    # entire SSE response. Commit is used (rather than rollback) so a future
    # tool that deliberately writes is not silently discarded.
    if db_session is not None:
        await db_session.commit()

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
