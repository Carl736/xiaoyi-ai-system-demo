from typing import Optional, List

from sqlalchemy.ext.asyncio import AsyncSession

from app.model.chat_history import ChatHistory
from app.service.agent_service import collect_agent_stream
from app.service.memory_service import extract_user_memories,create_user_memory
from sqlalchemy.exc import IntegrityError
from app.config import settings
from app.service.agent_graph import run_graph_stream
from app.service.answer_cache import (
    build_answer_cache_key,
    get_cached_answer,
    invalidate_user_answer_cache,
    is_question_cacheable,
    set_cached_answer,
)
async def ask_question(
    question: str,
    db: AsyncSession,
    user_id: int,
    document_ids: Optional[List[str]] = None,
):
    """
    Chat Service

    负责：
    1. 接收用户问题
    2. 调用 Agent
    3. 返回最终答案
    """

    # 可缓存问题先查 Redis。命中就直接返回，API 层仍会照常保存聊天记录。
    cache_key = None
    if is_question_cacheable(question):
        cache_key = build_answer_cache_key(
            question=question,
            user_id=user_id,
            document_ids=document_ids,
        )
        cached_answer = await get_cached_answer(cache_key)
        if cached_answer is not None:
            return cached_answer

    # 消费流式 Agent 的 done 事件，保持 API 层返回字符串。

    #开关：手写和langgraph并行，以后想用graph就调setting为true
    if not settings.settings.use_langgraph_agent :
        result = await collect_agent_stream(
            question=question,
            user_id=user_id,
            db=db,
            document_ids=document_ids,
        )
    else:
        result=None
        async for event in run_graph_stream(question,user_id,db,document_ids):
            if event.get("type") == "done":
                result=event

        if result is None:
            raise RuntimeError("LangGraph 执行未返回 done 事件")

    memories=[]
    memory_added = False
    memory_processing_succeeded = True
    try:
        memories=await extract_user_memories(question)
        for memory in memories:
            try:
                async with db.begin_nested():
                    #在当前数据库事务里面开一个小事务，如果失败回滚，但是不会影响其他记忆的写入
                    await create_user_memory(
                        user_id=user_id,
                        content=memory,
                        db=db
                    )
                memory_added = True
            except IntegrityError:
                print(f"用户 {user_id} 的重复记忆已跳过：{memory}")
        if memory_added:
            await invalidate_user_answer_cache(user_id)
    except Exception as e:
        await db.rollback()#撤销本次未提交的记忆写入
        print(f"抽取记忆失败，错误原因：{e}")
        memory_processing_succeeded = False


    answer = result["answer"]
    truncated = result.get("truncated", False)

    # 记忆变化后本轮答案基于旧上下文生成；截断或记忆抽取失败的结果也不缓存。
    if (
        cache_key is not None
        and not truncated
        and not memory_added
        and memory_processing_succeeded
        and answer
    ):
        await set_cached_answer(cache_key, answer)

    return answer


async def save_chat(
    db: AsyncSession,
    user_id: int,
    question: str,
    answer: str,
):
    """
    保存聊天记录
    """

    chat = ChatHistory(
        user_id=user_id,
        question=question,
        answer=answer,
    )

    db.add(chat)

    await db.commit()
    await db.refresh(chat)

    return chat
