import json
import logging

from langchain_openai import ChatOpenAI
from langgraph.graph import StateGraph, START, END
from langgraph.runtime import Runtime
from langchain_core.messages import SystemMessage, ToolMessage, trim_messages

from sqlalchemy.exc import SQLAlchemyError

from agent import AgentContext, AgentState, AGENT_SYSTEM_PROMPT
from core import settings, client_message
from tools import tool_schemas, TOOLS_MAP

logger = logging.getLogger(__name__)

llm = ChatOpenAI(
    model=settings.LLM,
    base_url="https://openrouter.ai/api/v1",
    api_key=settings.OPENROUTER_API_KEY,
    streaming=True,
).bind_tools(
    tools=tool_schemas,
    tool_choice=settings.TOOL_CHOICE,
    parallel_tool_calls=settings.PARALLEL_TOOL_CALL)


def get_llm():
    """
    Returns the bound chat model.

    Kept as a factory so tests and scripts can substitute a stub model without
    re-running module import, which would otherwise require live API keys.
    """
    return llm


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
        include_system=True
    )
    
    response = await llm.ainvoke(_messages)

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
        tool_args = tool_call.get("args") or {}
        tool_call_id = tool_call.get("id") or f"call_{tool_name}"

        writer(
            {
                "type": "tool_start", "name": tool_name,
                "status": f"Running {tool_name}..."
            }
        )

        if user_id is None:
            logger.error("Tool %s called without a user context", tool_name)
            formatted_result = json.dumps(
                {"error": "User context is missing. Cannot run tools."}
            )
            tool_responses.append(ToolMessage(
                content=formatted_result,
                tool_call_id=tool_call_id,
                name=tool_name,
            ))
            writer({"type": "tool_end", "name": tool_name})
            continue

        try:
            tool_function = TOOLS_MAP.get(tool_name)

            if not tool_function:
                raise ValueError(f"Tool {tool_name} not found in registry.")
            
            raw_result = await tool_function(
                **tool_args, 
                db_session=db_session,
                user_id=user_id
            )

            if tool_name == "hybrid_search":
                sources = []

                if isinstance(raw_result, list):
                    for row in raw_result:
                        if not isinstance(row, dict):
                            continue

                        document_id = row.get("document_id")
                        label = row.get("source")

                        # Ignore informational/error objects that aren't search results.
                        if not document_id or not label:
                            continue

                        sources.append({
                            "label": label,
                            "filename": label,
                            "document_id": document_id,
                            "chunk": row.get("chunk_index"),
                            "score": row.get("relevance_score"),
                            "snippet": str(row.get("content", ""))[:300],
                        })

                if sources:
                    writer({
                        "type": "sources",
                        "sources": sources,
                    })

            formatted_result = json.dumps(raw_result, default=str)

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
            formatted_result = json.dumps(
                {"error": f"Error executing {tool_name}: {client_message(e)}"}
            )

        tool_message = ToolMessage(
            content=formatted_result,
            tool_call_id=tool_call_id,
            name=tool_name
        )
        tool_responses.append(tool_message)

        writer(
            {
                "type": "tool_end", "name": tool_name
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
workflow.add_conditional_edges(
    "agent",
    decision,
    {
        "tools": "tools",
        END: END
    }
)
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