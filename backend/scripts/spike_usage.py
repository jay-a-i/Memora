"""One-shot OpenRouter spike for streamed token usage.

Run from ``backend/`` with the real ``app.env`` loaded:

    python scripts/spike_usage.py

This deliberately makes one provider call. It is not imported by the app.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from langchain_core.messages import HumanMessage  # noqa: E402
from langchain_openai import ChatOpenAI  # noqa: E402

from core.config import settings  # noqa: E402


async def main() -> None:
    llm = ChatOpenAI(
        model=settings.LLM,
        base_url="https://openrouter.ai/api/v1",
        api_key=settings.OPENROUTER_API_KEY,
        streaming=True,
        stream_usage=True,
    )
    response = await llm.ainvoke(
        [HumanMessage(content="Reply with exactly: usage spike OK")]
    )
    print(f"model: {settings.LLM}")
    print(f"usage_metadata: {response.usage_metadata}")
    print(f"response_metadata: {response.response_metadata}")


if __name__ == "__main__":
    asyncio.run(main())
