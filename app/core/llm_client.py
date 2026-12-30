from openai import AsyncOpenAI
from app.config import settings
import asyncio
import logging
import time
from typing import Any,AsyncIterator,Awaitable

logger = logging.getLogger(__name__)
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
    operation: str = "agent_stream",
    round_number: int | None = None,
) -> AsyncIterator[Any]:
    deadline = time.monotonic() + timeout_seconds
    started_at = time.perf_counter()
    request_open_ms = 0.0
    first_chunk_ms = None
    chunk_count = 0
    outcome = "ok"

    try:
        phase_started = time.perf_counter()
        try:
            stream = await asyncio.wait_for(
                stream_request,
                timeout=timeout_seconds,
            )
        finally:
            request_open_ms = (time.perf_counter() - phase_started) * 1000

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

                if first_chunk_ms is None:
                    first_chunk_ms = (time.perf_counter() - started_at) * 1000
                chunk_count += 1
                yield chunk
    except BaseException as error:
        outcome = type(error).__name__
        raise
    finally:
        logger.info(
            "LLM 流式调用耗时 operation=%s round=%s request_open_ms=%.1f "
            "first_chunk_ms=%s total_ms=%.1f chunks=%s outcome=%s",
            operation,
            round_number if round_number is not None else "-",
            request_open_ms,
            f"{first_chunk_ms:.1f}" if first_chunk_ms is not None else "-",
            (time.perf_counter() - started_at) * 1000,
            chunk_count,
            outcome,
        )
