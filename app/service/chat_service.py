from typing import Optional, List
from app.service.agent_task_synthesizer import synthesize_task_results
from sqlalchemy.ext.asyncio import AsyncSession
from app.service.agent_task_planner import plan_agent_tasks
from app.service.agent_task_runner import execute_task_plan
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

async def run_single_agent_task(
        question:str,
        user_id:int,
        db:AsyncSession,
        document_ids:Optional[List[str]]=None,
)->dict:
    """执行一子任务，返回Agent的完整结果"""
    if not settings.settings.use_langgraph_agent:
        return await collect_agent_stream(
            question=question,
            user_id=user_id,
            db=db,
            document_ids=document_ids
        )
    result=None#准备一个变量，等着保存LangGraph最后的done事件

    async for event in run_graph_stream(
        question=question,
        user_id=user_id,
        db=db,
        document_ids=document_ids
    ):
        if event.get("type")=="done":
            result=event
    if result is None:
        raise RuntimeError("LangFraph执行未返还done事件")

    return {
        "answer": result["answer"],
        "iterations_used": result.get("iterations_used", 0),
        "tool_calls": result.get("tool_calls", []),
        "truncated": result.get("truncated", False),
    }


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

    # 先把复合请求拆成任务，再按依赖关系执行。
    #规划器生成的任务列表：穿进去的是用户的原始问题
    planned_tasks = await plan_agent_tasks(
        question=question,
        document_ids=document_ids,
    )

    #调度器执行后的任务列表：拿到整份计划之后，并发执行已就绪的任务
    task_results = await execute_task_plan(
        tasks=planned_tasks,
        user_id=user_id,
        document_ids=document_ids,
        worker=run_single_agent_task,
    )

    # 判断是否全部任务都成功
    all_tasks_succeeded = all(
        task["status"] == "succeeded"
        for task in task_results
    )
    #只有一道任务时，保持原来的回答样子
    if len(task_results) == 1:
        task = task_results[0]
        task_result = task.get("result") or {}
        answer = task_result.get("answer", "")

        if task["status"] == "incomplete":
            answer = "这项任务未能完整完成。\n\n" + answer
        elif task["status"] != "succeeded":
            answer = "这项任务未能完成，请稍后重试。"
    #多道任务时，逐项生成答案段落
    else:
        answer_sections = []

        for number, task in enumerate(task_results, start=1):
            title = task.get("question", f"任务 {number}")
            status = task["status"]
            task_result = task.get("result") or {}

            if status == "succeeded":
                task_answer = task_result.get("answer", "")
            elif status == "incomplete":
                partial_answer = task_result.get("answer", "")
                task_answer = (
                        "任务未完整完成，以下是当前结果：\n"
                        + partial_answer
                )
            elif status == "blocked":
                task_answer = "由于前置任务未完成，这项任务没有执行。"
            else:
                task_answer = "这项任务执行失败，请稍后重试。"

            all_tasks_succeeded = all(
                task["status"] == "succeeded"
                for task in task_results
            )

            if len(task_results) == 1:
                task = task_results[0]
                task_result = task.get("result") or {}
                answer = task_result.get("answer", "")

                if task["status"] == "incomplete":
                    answer = "这项任务未能完整完成。\n\n" + answer
                elif task["status"] != "succeeded":
                    answer = "这项任务未能完成，请稍后重试。"
            else:
                answer = await synthesize_task_results(
                    original_question=question,
                    task_results=task_results,
                )

            truncated = not all_tasks_succeeded

        answer = "\n\n".join(answer_sections)

    # 只有所有子任务成功完成时，才允许把总答案写进缓存。
    truncated = not all_tasks_succeeded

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
