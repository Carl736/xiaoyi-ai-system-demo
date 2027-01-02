import json
import logging
import time
from typing import Any, Optional, List
from uuid import uuid4

from app.model.agent_run import AgentRunStatus
from app.service.agent_task_synthesizer import synthesize_task_results
from sqlalchemy.ext.asyncio import AsyncSession
from app.service.agent_task_planner import plan_agent_tasks
from app.service.agent_task_runner import execute_task_plan
from app.service.agent_user_context import AgentUserContext, prepare_agent_user_context
from app.model.chat_history import ChatHistory
from app.service.agent_service import collect_agent_stream
from app.service.memory_service import extract_user_memories,create_user_memory
from sqlalchemy.exc import IntegrityError
from app.config import settings
from app.service.agent_graph import run_graph_stream
from app.service.agent_run_service import (
    create_agent_run,
    prepare_agent_run_for_resume,
    update_agent_run_status,
)
from app.service.answer_cache import (
    build_answer_cache_key,
    get_cached_answer,
    invalidate_user_answer_cache,
    is_question_cacheable,
    set_cached_answer,
)

logger = logging.getLogger(__name__)


def _decode_json_text(value: Optional[str], default: Any) -> Any:
    """读取数据库中的 JSON 文本；损坏时回退到调用方给定的默认值。"""
    if not value:
        return default

    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default

async def run_single_agent_task(
        question:str,
        user_id:int,
        db:AsyncSession,
        document_ids:Optional[List[str]]=None,
        agent_role:str="general",
        task_question:Optional[str]=None,
        has_dependency_results:bool=False,
        complexity:Optional[str]=None,
        user_context:AgentUserContext | None=None,
)->dict:
    """执行一子任务，返回Agent的完整结果"""
    if not settings.settings.use_langgraph_agent:
        return await collect_agent_stream(
            question=question,
            user_id=user_id,
            db=db,
            document_ids=document_ids,
            agent_role=agent_role,
            task_question=task_question,
            has_dependency_results=has_dependency_results,
            complexity=complexity,
            user_context=user_context,
        )
    result=None#准备一个变量，等着保存LangGraph最后的done事件

    async for event in run_graph_stream(
        question=question,
        user_id=user_id,
        db=db,
        document_ids=document_ids,
        agent_role=agent_role,
        task_question=task_question,
        has_dependency_results=has_dependency_results,
        complexity=complexity,
        user_context=user_context,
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
) -> tuple[str, Optional[str]]:
    """
    Chat Service

    负责：
    1. 接收用户问题
    2. 调用 Agent
    3. 返回最终答案
    """
    total_started = time.perf_counter()
    cache_lookup_ms = 0.0
    planning_ms = 0.0
    context_ms = 0.0
    execution_ms = 0.0
    synthesis_ms = 0.0
    memory_ms = 0.0
    cache_write_ms = 0.0

    # 可缓存问题先查 Redis。命中就直接返回，API 层仍会照常保存聊天记录。
    cache_key = None
    #判断当前问题是否适合缓存
    if is_question_cacheable(question):
        cache_key = build_answer_cache_key(
            question=question,
            user_id=user_id,
            document_ids=document_ids,
        )
        phase_started = time.perf_counter()
        cached_answer = await get_cached_answer(cache_key)
        cache_lookup_ms = (time.perf_counter() - phase_started) * 1000
        if cached_answer is not None:
            logger.info(
                "Chat Service 阶段耗时 user_id=%s cache_hit=true "
                "cache_lookup_ms=%.1f total_ms=%.1f",
                user_id,
                cache_lookup_ms,
                (time.perf_counter() - total_started) * 1000,
            )
            return cached_answer, None

    # 先把复合请求拆成任务，再按依赖关系执行。
    #规划器生成的任务列表：穿进去的是用户的原始问题
    phase_started = time.perf_counter()
    try:
        #进入多Agent的第一步
        #里面装的是一整个任务列表
        planned_tasks = await plan_agent_tasks(
            question=question,
            document_ids=document_ids,
        )
    except ValueError as error:
        logger.warning(
            "任务规划失败，使用单任务执行 error=%s",
            error,
        )

        planned_tasks = [{
            "task_id": "t1",
            "question": question,
            "depends_on": [],
            "tool_hints": [],
            "status": "pending",
            "result": None,
        }]
    planning_ms = (time.perf_counter() - phase_started) * 1000
    run_id = str(uuid4())

    await create_agent_run(
        db=db,
        run_id=run_id,
        user_id=user_id,
        original_question=question,
        document_ids=document_ids,
        tasks=planned_tasks,
    )
    logger.info(
        "Agent 运行记录已创建 user_id=%s run_id=%s task_count=%s",
        user_id,
        run_id,
        len(planned_tasks),
    )
    phase_started = time.perf_counter()
    user_context = await prepare_agent_user_context(user_id=user_id, db=db)
    context_ms = (time.perf_counter() - phase_started) * 1000

    #调度器执行后的任务列表：拿到整份计划之后，并发执行已就绪的任务
    phase_started = time.perf_counter()
    try:
        task_results = await execute_task_plan(
            tasks=planned_tasks,
            user_id=user_id,
            document_ids=document_ids,
            worker=run_single_agent_task,
            db=db,
            run_id=run_id,
            user_context=user_context,
        )
    except Exception as error:
        await db.rollback()
        await update_agent_run_status(
            db=db,
            run_id=run_id,
            user_id=user_id,
            status=AgentRunStatus.PARTIAL,
            error_message=f"{type(error).__name__}: {error}"[:2000],
        )
        logger.exception(
            "Agent 运行中断 user_id=%s run_id=%s",
            user_id,
            run_id,
        )
        raise
    execution_ms = (time.perf_counter() - phase_started) * 1000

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
    # 多道任务时，由汇总器合并各子任务结果。
    else:
        phase_started = time.perf_counter()
        try:
            answer = await synthesize_task_results(
                original_question=question,
                task_results=task_results,
            )
        except Exception as error:
            await db.rollback()
            await update_agent_run_status(
                db=db,
                run_id=run_id,
                user_id=user_id,
                status=AgentRunStatus.PARTIAL,
                error_message=f"{type(error).__name__}: {error}"[:2000],
            )
            logger.exception(
                "Agent 答案汇总失败 user_id=%s run_id=%s",
                user_id,
                run_id,
            )
            raise
        synthesis_ms = (time.perf_counter() - phase_started) * 1000

    # 只有所有子任务成功完成时，才允许把总答案写进缓存。
    truncated = not all_tasks_succeeded
    task_statuses = [
        task["status"]
        for task in task_results
    ]

    if all(status == "succeeded" for status in task_statuses):
        run_status = AgentRunStatus.COMPLETED
    elif any(
            status in {"succeeded", "incomplete"}
            for status in task_statuses
    ):
        run_status = AgentRunStatus.PARTIAL
    else:
        run_status = AgentRunStatus.FAILED

    await update_agent_run_status(
        db=db,
        run_id=run_id,
        user_id=user_id,
        status=run_status,
    )

    memories=[]
    memory_added = False
    memory_processing_succeeded = True
    phase_started = time.perf_counter()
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
    finally:
        memory_ms = (time.perf_counter() - phase_started) * 1000

    # 记忆变化后本轮答案基于旧上下文生成；截断或记忆抽取失败的结果也不缓存。
    if (
        cache_key is not None
        and not truncated
        and not memory_added
        and memory_processing_succeeded
        and answer
    ):
        phase_started = time.perf_counter()
        await set_cached_answer(cache_key, answer)
        cache_write_ms = (time.perf_counter() - phase_started) * 1000

    logger.info(
        "Chat Service 阶段耗时 user_id=%s cache_hit=false "
        "cache_lookup_ms=%.1f planning_ms=%.1f context_ms=%.1f execution_ms=%.1f "
        "synthesis_ms=%.1f memory_ms=%.1f cache_write_ms=%.1f "
        "total_ms=%.1f task_count=%s truncated=%s answer_chars=%s",
        user_id,
        cache_lookup_ms,
        planning_ms,
        context_ms,
        execution_ms,
        synthesis_ms,
        memory_ms,
        cache_write_ms,
        (time.perf_counter() - total_started) * 1000,
        len(task_results),
        truncated,
        len(answer),
    )

    return answer, run_id


async def resume_agent_run(
    db: AsyncSession,
    user_id: int,
    run_id: str,
) -> Optional[dict[str, Any]]:
    """从数据库恢复未完成任务，并复用已经成功的子任务结果。"""
    prepared = await prepare_agent_run_for_resume(
        db=db,
        run_id=run_id,
        user_id=user_id,
    )

    if prepared is None:
        return None

    run_record, task_records = prepared
    document_ids_value = _decode_json_text(
        run_record.document_ids_json,
        [],
    )
    document_ids = (
        document_ids_value
        if isinstance(document_ids_value, list)
        else []
    )

    tasks = []
    for task_record in task_records:
        result = _decode_json_text(task_record.result_json, None)
        status = task_record.status.value

        # 成功任务必须有可复用的结果；缺失时重新执行它。
        if status == "succeeded" and not isinstance(result, dict):
            status = "pending"

        tasks.append({
            "task_id": task_record.task_id,
            "question": task_record.question,
            "depends_on": _decode_json_text(
                task_record.depends_on_json,
                [],
            ),
            "tool_hints": _decode_json_text(
                task_record.tool_hints_json,
                [],
            ),
            "agent_role": task_record.agent_role,
            "status": status,
            "attempt_count": (
                task_record.attempt_count
                if status == "succeeded"
                else 0
            ),
            "result": result if status == "succeeded" else None,
            "last_result": _decode_json_text(
                task_record.last_result_json,
                None,
            ),
            "error": task_record.error_message,
        })

    try:
        user_context = await prepare_agent_user_context(
            user_id=user_id,
            db=db,
        )

        task_results = await execute_task_plan(
            tasks=tasks,
            user_id=user_id,
            document_ids=document_ids,
            worker=run_single_agent_task,
            db=db,
            run_id=run_id,
            user_context=user_context,
        )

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
                original_question=run_record.original_question,
                task_results=task_results,
            )

        statuses = [task["status"] for task in task_results]
        if all(status == "succeeded" for status in statuses):
            run_status = AgentRunStatus.COMPLETED
        elif any(status in {"succeeded", "incomplete"} for status in statuses):
            run_status = AgentRunStatus.PARTIAL
        else:
            run_status = AgentRunStatus.FAILED

        await update_agent_run_status(
            db=db,
            run_id=run_id,
            user_id=user_id,
            status=run_status,
            error_message=None,
        )

        return {
            "run_id": run_id,
            "question": run_record.original_question,
            "answer": answer,
            "status": run_status.value,
            "truncated": not all_tasks_succeeded,
        }
    except Exception as error:
        await db.rollback()
        try:
            await update_agent_run_status(
                db=db,
                run_id=run_id,
                user_id=user_id,
                status=AgentRunStatus.PARTIAL,
                error_message=f"{type(error).__name__}: {error}"[:2000],
            )
        except Exception:
            logger.exception(
                "保存 Agent 恢复失败状态失败 user_id=%s run_id=%s",
                user_id,
                run_id,
            )

        logger.exception(
            "Agent 断点恢复失败 user_id=%s run_id=%s",
            user_id,
            run_id,
        )
        raise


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
