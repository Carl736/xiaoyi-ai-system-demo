"""Prepare one immutable user-context snapshot per chat request."""

from dataclasses import dataclass
import logging
import time

from sqlalchemy.ext.asyncio import AsyncSession

from app.service.memory_service import (
    create_or_update_summary,
    get_chat_history,
    get_recent_summary,
    get_user_memories,
    select_history_with_budget,
    summary_process,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentUserContext:
    long_term_memories: tuple[str, ...]
    short_term_summary: str | None
    recent_dialogue: tuple[tuple[str, str], ...]
    history_count: int


async def prepare_agent_user_context(
    user_id: int,
    db: AsyncSession,
) -> AgentUserContext:
    started = time.perf_counter()
    history = await get_chat_history(user_id=user_id, db=db, limit=6)
    memories = await get_user_memories(user_id=user_id, db=db, limit=20)
    cut_history, save_history = select_history_with_budget(history=history)

    summary_record = None
    summary_read_failed = False
    try:
        async with db.begin_nested():
            summary_record = await get_recent_summary(user_id=user_id, db=db)
    except Exception:
        summary_record = None
        summary_read_failed = True
        logger.warning("读取摘要失败 user_id=%s", user_id, exc_info=True)

    previous_summary = summary_record.content if summary_record else None
    covered_id = (
        summary_record.covered_through_chat_id if summary_record else None
    )
    cut_sum = [
        item for item in cut_history
        if covered_id is None or item.id > covered_id
    ]
    summary = previous_summary

    if cut_sum and not summary_read_failed:
        logger.info(
            "开始生成短期摘要user_id=%s dropped_rounds=%d",
            user_id,
            len(cut_sum),
        )
        try:
            new_summary = await summary_process(previous_summary, cut_sum)
            async with db.begin_nested():
                await create_or_update_summary(
                    user_id=user_id,
                    content=new_summary,
                    covered_through_chat_id=max(item.id for item in cut_sum),
                    db=db,
                )
            summary = new_summary
        except Exception:
            logger.warning(
                "短期摘要失败，回退到旧摘要或纯截断 user_id=%s",
                user_id,
                exc_info=True,
            )

    context = AgentUserContext(
        long_term_memories=tuple(memory.content for memory in memories),
        short_term_summary=summary,
        recent_dialogue=tuple((item.question, item.answer) for item in save_history),
        history_count=len(history),
    )
    logger.info(
        "用户上下文准备耗时 user_id=%s history_count=%d memory_count=%d "
        "kept_rounds=%d dropped_rounds=%d elapsed_ms=%.1f",
        user_id,
        len(history),
        len(memories),
        len(save_history),
        len(cut_history),
        (time.perf_counter() - started) * 1000,
    )
    return context


def build_agent_messages(
    context: AgentUserContext,
    role_prompt: str,
    question: str,
) -> list[dict[str, str]]:
    """Build a fresh message list for each task from the shared snapshot."""
    messages = [{"role": "system", "content": role_prompt}]
    if context.long_term_memories:
        messages.append({
            "role": "system",
            "content": "以下是关于当前用户的长期记忆：\n"
            + "\n".join(context.long_term_memories),
        })
    if context.short_term_summary:
        messages.append({
            "role": "system",
            "content": "以下是该用户的短期摘要\n" + context.short_term_summary,
        })
    for question_text, answer_text in context.recent_dialogue:
        messages.append({"role": "user", "content": question_text})
        messages.append({"role": "assistant", "content": answer_text})
    messages.append({"role": "user", "content": question})
    return messages
