import logging
import os
import uuid

from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
from langgraph.prebuilt import create_react_agent
from new_relic_tracing import WeatherTrace

try:
    from langgraph.errors import GraphRecursionError
except ImportError:
    class GraphRecursionError(Exception):
        pass

from session_store import (
    SessionStore,
    build_llm_user_message,
    update_session_from_turn,
)
from tools import convert_temperature, get_weather, get_weather_forecast

load_dotenv()

logger = logging.getLogger(__name__)

TOOLS = [get_weather, get_weather_forecast, convert_temperature]

SYSTEM_PROMPT = (
    "You are a helpful weather assistant. "
    "Use the get_weather tool when the user asks about current weather in a city. "
    "Use get_weather_forecast for upcoming weather and convert_temperature for unit conversions. "
    "If the city is ambiguous, ask a brief clarifying question."
)

LLM_TIMEOUT_SECONDS = 60

session_store = SessionStore()


class AgentError(Exception):
    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        self.message = message
        super().__init__(message)


def create_llm() -> ChatOpenAI:
    """Build the shared ChatOpenAI client (reused across requests)."""
    return ChatOpenAI(
        model=os.getenv("OPENAI_MODEL", "openai.gpt-oss-20b"),
        api_key=os.environ["OPENAI_API_KEY"],
        base_url=os.environ["OPENAI_BASE_URL"],
        temperature=0,
        timeout=LLM_TIMEOUT_SECONDS,
        max_retries=0,
    )


def create_weather_agent(llm: ChatOpenAI | None = None, session_id: str | None = None):
    """Build a compiled LangGraph ReAct agent (langgraph.prebuilt.create_react_agent).

    When session_id is set, it is sent as an x-session-id header on every LLM call so
    the Akto gateway can apply session-based guardrails. Tools are bound before the
    header binding because create_react_agent skips re-binding on pre-bound models.
    """
    if llm is None:
        llm = create_llm()

    model = llm.bind_tools(TOOLS)
    if session_id:
        model = model.bind(extra_headers={"x-session-id": session_id})

    return create_react_agent(
        model,
        TOOLS,
        prompt=SYSTEM_PROMPT,
    )


def _normalize_content(content) -> str | None:
    if content is None:
        return None
    if isinstance(content, str):
        text = content.strip()
        return text or None
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
        text = "\n".join(part for part in parts if part).strip()
        return text or None
    text = str(content).strip()
    return text or None


def extract_reply(result: dict) -> str:
    messages = result.get("messages") or []
    for message in reversed(messages):
        if type(message).__name__ in {"HumanMessage", "ToolMessage"}:
            continue

        content = _normalize_content(getattr(message, "content", None))
        if content:
            return content

    raise AgentError(502, "Agent returned no text response")


def invoke_agent(agent, message: str, thread_id: str) -> tuple[str, str | None]:
    session = session_store.get_or_create(thread_id)
    llm_message = build_llm_user_message(session, message)
    trace = WeatherTrace.configured(thread_id, message)
    reply = None

    try:
        config = {"callbacks": [trace]} if trace else None
        result = agent.invoke({"messages": [("user", llm_message)]}, config=config)
        reply = extract_reply(result)
        update_session_from_turn(session, message, reply, result["messages"])
    except AgentError:
        raise
    except GraphRecursionError as exc:
        logger.warning("Agent recursion limit hit for thread %s", thread_id)
        raise AgentError(
            502,
            "Agent took too many steps. Try a simpler question.",
        ) from exc
    except Exception as exc:
        logger.exception("Agent invoke failed for thread %s", thread_id)
        raise AgentError(
            502,
            "Weather agent is temporarily unavailable. Please try again.",
        ) from exc
    finally:
        trace_id = trace.finish(reply) if trace else None
    return reply, trace_id


def clear_session(thread_id: str) -> None:
    session_store.clear(thread_id)


def main():
    agent = create_weather_agent()
    thread_id = str(uuid.uuid4())

    print("Weather agent (Bedrock Mantle). Type 'quit' to exit.")
    print(f"Session: {thread_id}\n")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nBye.")
            break

        if not user_input:
            continue
        if user_input.lower() in {"quit", "exit", "q"}:
            print("Bye.")
            break

        try:
            reply, trace_id = invoke_agent(agent, user_input, thread_id)
        except AgentError as exc:
            print(f"\nAgent error: {exc.message}\n")
            continue

        print(f"\nAgent: {reply}\n")
        if trace_id:
            print(f"New Relic trace: {trace_id}\n")


if __name__ == "__main__":
    main()
