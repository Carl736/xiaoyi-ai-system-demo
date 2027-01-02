from openai import AsyncOpenAI
from app.core.model_registry import (
    DEFAULT_MODEL_ID,
    get_model_config,
)
import asyncio
import logging
import time
from typing import Any,AsyncIterator,Awaitable

logger = logging.getLogger(__name__)
LLM_RESPONSE_TIMEOUT_SECONDS=120.0


_client_cache: dict[str, AsyncOpenAI] = {}

def get_llm_client(
    model_id: str = DEFAULT_MODEL_ID,
) -> AsyncOpenAI:
    """根据模型 ID 取得可复用的异步模型客户端。"""

    cached_client = _client_cache.get(model_id)

    if cached_client is not None:
        return cached_client

    model_config = get_model_config(model_id)

    llm_client = AsyncOpenAI(
        api_key=model_config.api_key,
        base_url=model_config.base_url,
        timeout=model_config.timeout_seconds,
        max_retries=model_config.max_retries,
    )

    _client_cache[model_id] = llm_client
    return llm_client


# 保留旧变量名，让现有调用代码暂时继续使用默认模型客户端。
client = get_llm_client(DEFAULT_MODEL_ID)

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
