from openai import AsyncOpenAI
from app.config import settings
import asyncio
import time
from typing import Any,AsyncIterator,Awaitable

LLM_RESPONSE_TIMEOUT_SECONDS=120.0

client = AsyncOpenAI(
    api_key=settings.settings.deepseek_api_key,
    base_url="https://api.deepseek.com/v1",
    timeout=90.0,
    max_retries=1,
)

async def iter_llm_stream_with_timeout(
    stream_request: Awaitable[Any],
    timeout_seconds: float = LLM_RESPONSE_TIMEOUT_SECONDS,
) -> AsyncIterator[Any]:
    deadline = time.monotonic() + timeout_seconds

    stream = await asyncio.wait_for(
        stream_request,
        timeout=timeout_seconds,
    )

    async with stream:
        iterator = stream.__aiter__()

        while True:
            remaining_seconds = deadline - time.monotonic()
            if remaining_seconds <= 0:
                raise asyncio.TimeoutError

            try:
                chunk = await asyncio.wait_for(
                    iterator.__anext__(),
                    timeout=remaining_seconds,
                )
            except StopAsyncIteration:
                return

            yield chunk