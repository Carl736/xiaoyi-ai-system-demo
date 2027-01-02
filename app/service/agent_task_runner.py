#任务调度器：按任务依赖分批执行
import asyncio
import logging
import time
from typing import Any,Awaitable,Callable,Dict,List,Optional
from app.db.database import AsyncSessionLocal
from app.service.agent_roles import normalize_agent_role
from app.service.agent_user_context import AgentUserContext
from sqlalchemy.ext.asyncio import AsyncSession

from app.model.agent_run import AgentRunStatus
from app.service.agent_run_service import (
    save_agent_task_snapshot,
    update_agent_run_status,
)
logger = logging.getLogger(__name__)

MAX_PARALLEL_SUBTASKS=3 #并发上限和worker类型：最多同时跑三道子任务

MAX_TASK_ATTEMPTS=2#设定尝试上限

AgentTaskWorker=Callable[...,Awaitable[Dict[str,Any]]]



#每个并发任务怎么真正运行Agent
async def run_one_planned_task(
        task:Dict[str,Any],
        task_by_id:Dict[str,Dict[str,Any]],
        user_id:int,
        document_ids:Optional[List[str]],
        worker:AgentTaskWorker,
        semaphore:asyncio.Semaphore,
        user_context:AgentUserContext | None=None,
)->Dict[str,Any]:
    """执行一个已经就绪的任务，并把前置任务结果交给他"""
    task_started = time.perf_counter()
    agent_role=normalize_agent_role(task.get("agent_role"))
    complexity = classify_task_complexity(task)
    semaphore_wait_ms = 0.0
    worker_ms = 0.0
    #传前置结果：
    dependency_sections=[]
    has_dependency_results = bool(task["depends_on"])#True：有前置结果

    for dependency_id in task["depends_on"]:
        dependency=task_by_id[dependency_id]#得到tn的整个字典
        dependency_result=dependency.get("result") or {}#得到t1执行结果
        dependency_answer=dependency_result.get("answer" ,"")#得到t1执行结果里面的具体回答，即前置结果

        if(
            dependency["status"]!="succeeded"
            or not isinstance(dependency_answer,str)
            or not dependency_answer.strip()
        ):
            has_dependency_results=False#出问题了就显示没有前置结果
        dependency_sections.append(
            f"前置任务{dependency_id}:{dependency['question']}\n"
            f"前置任务结果：{dependency_answer}"
        )
        #循环后得到的数据结构
        # dependency_sections = [
        #     "前置任务t1:计算 23×17\n前置任务结果：23×17=391",
        #     "前置任务t2:计算 128×36\n前置任务结果：128×36=4608"
        # ]

    full_question=task["question"]

    if dependency_sections:
        full_question += (
                "\n\n请结合以下已完成的前置任务结果回答：\n"
                + "\n\n".join(dependency_sections)
        )

    semaphore_started = time.perf_counter()
    try:
        #真正调用Worker
        async with semaphore:
            semaphore_wait_ms = (time.perf_counter() - semaphore_started) * 1000
            #AsyncSessionLocal 每次都会创建独立数据库会话
            async with AsyncSessionLocal() as task_db:
                worker_started = time.perf_counter()
                try:
                    return await worker(
                        question=full_question,
                        user_id=user_id,
                        db=task_db,
                        document_ids=document_ids,
                        agent_role=agent_role,
                        task_question=task["question"],
                        has_dependency_results=has_dependency_results,
                        user_context=user_context,
                        complexity=complexity,
                    )
                finally:
                    worker_ms = (time.perf_counter() - worker_started) * 1000
    finally:
        logger.info(
            "Agent 子任务耗时 user_id=%s task_id=%s "
            "agent_role=%s semaphore_wait_ms=%.1f "
            "worker_ms=%.1f total_ms=%.1f",
            user_id,
            task["task_id"],
            agent_role,
            semaphore_wait_ms,
            worker_ms,
            (time.perf_counter() - task_started) * 1000,
        )

def classify_task_complexity(task:Dict[str,Any])->str:
    """根据任务的角色、依赖和工具提示，判断任务复杂度"""
    agent_role=normalize_agent_role(task.get("agent_role"))
    dependencies=task.get("depends_on") or []
    tool_hints=task.get("tool_hints") or []
    if dependencies:
        return "complex"

    if agent_role == "calculator":
        return "simple"

    if len(set(tool_hints)) >= 2:
        return "complex"

    return "normal"
async def execute_task_plan(
        tasks: List[Dict[str, Any]],
        user_id: int,
        document_ids: Optional[List[str]],
        worker: AgentTaskWorker,
        db: AsyncSession,
        run_id: str,
        user_context: AgentUserContext | None = None,
) -> List[Dict[str, Any]]:
    """按依赖关系分批执行任务，并返回每项任务的状态和结果"""

    #建立任务索引
    task_by_id={
        task["task_id"]:dict(task)
        for task in tasks
    }

    if len(task_by_id) != len(tasks):
        raise ValueError("任务计划中存在重复task_id")
    for task in task_by_id.values():
        task.setdefault("attempt_count",0)
        task.setdefault("last_result",None)

    await update_agent_run_status(
        db=db,
        run_id=run_id,
        user_id=user_id,
        status=AgentRunStatus.RUNNING,
    )

    #创建并发限制
    semaphore=asyncio.Semaphore(MAX_PARALLEL_SUBTASKS)

    #一直循环
    #第一轮找哪些任务还没执行？那些任务已经就绪？执行一批
    #第二轮更新状态，找新就绪的任务，再执行一批
    #第三轮再检查状态，没有待执行的任务就退出
    while True:
        pending_tasks=[
            task
            for task in task_by_id.values()
            if task["status"] == "pending"
        ]

        if not pending_tasks:
            break#没有待执行任务了就直接退出

        #前置任务失败或者没完成时，下游任务不能安全执行
        for task in pending_tasks:

            failed_dependencies = [
                dependency_id
                for dependency_id in task["depends_on"]
                if task_by_id[dependency_id]["status"] in {"failed", "incomplete", "blocked"}
            ]

            #因为前置任务执行失败，当前任务就被阻塞
            if failed_dependencies:
                task["status"]="blocked"
                task["error"]=(
                    "前置任务失败或未完成：" +",".join(failed_dependencies)
                )

                await save_agent_task_snapshot(
                    db=db,
                    run_id=run_id,
                    task=task,
                )

        pending_tasks=[
            task
            for task in task_by_id.values()
            if task["status"]=="pending"
        ]

        if not pending_tasks:
            continue

        #当前任务的所有依赖全部成功才能被视为就绪任务
        ready_tasks=[
            task
            for task in pending_tasks
            if all(
                task_by_id[dependency_id]["status"]=="succeeded"
                for dependency_id in task["depends_on"]
                )
        ]

        if not ready_tasks:
            raise RuntimeError("存在无法推进的任务依赖状态")

        #一次最多启动三项：更多就绪任务会在下一批执行
        current_batch=ready_tasks[:MAX_PARALLEL_SUBTASKS]
        for task in current_batch:
            task["status"] = "running"
            task["attempt_count"] += 1

            await save_agent_task_snapshot(
                db=db,
                run_id=run_id,
                task=task,
            )

        #gather并发运行并收集各自结果
        #gather支持异步并发，实际耗时受模型影响，工具执行和共享资源影响。
        outcomes=await asyncio.gather(
            *[
                run_one_planned_task(
                    task=task,
                    task_by_id=task_by_id,
                    user_id=user_id,
                    document_ids=document_ids,
                    worker=worker,
                    semaphore=semaphore,
                    user_context=user_context,
                )
                for task in current_batch
            ],
            return_exceptions=True#表示一项任务报错时，先把错误当做结果收集起来，其他任务也可以继续完成而不是整批中断
        )

        #把每个结果放回它所属的任务
        for task, outcome in zip(current_batch, outcomes):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome

            attempt_count = task["attempt_count"]

            #如果是异常：准备重试或最终判失败
            if isinstance(outcome, BaseException):
                error_message = (
                    f"{type(outcome).__name__}: {outcome}"
                )#可能得到：TimeoutError: model request timed out

                task["error"] = error_message

                #还有重试机会：把任务放回等待队列
                if attempt_count < MAX_TASK_ATTEMPTS:
                    task["status"] = "pending"
                    task["result"] = None

                    logger.warning(
                        "Agent 子任务失败，准备重试 user_id=%s task_id=%s "
                        "attempt=%s max_attempts=%s error=%s",
                        user_id,
                        task["task_id"],
                        attempt_count,
                        MAX_TASK_ATTEMPTS,
                        str(outcome)[:300],
                    )
                #如果没有重试机会，标记最终失败
                else:
                    task["status"] = "failed"
                    task["result"] = task.get("last_result")

                    logger.error(
                        "Agent 子任务重试耗尽 user_id=%s task_id=%s "
                        "attempts=%s error=%s",
                        user_id,
                        task["task_id"],
                        attempt_count,
                        str(outcome)[:300],
                    )
                await save_agent_task_snapshot(
                    db=db,
                    run_id=run_id,
                    task=task,
                )
                #对当前for说：“这项已经按异常处理完了，继续处理本批下一项任务”
                continue
            #结果不是异常，先存下正常返回值
            task["result"] = outcome

            #看答案是否被截断
            if outcome.get("truncated", False):
                #保存当前不完整答案，就算下一次异常，仍能保留这次拿到的部分答案
                task["last_result"] = outcome

                #如果不完整但还有一次机会：那就清掉当前结果，准备重试
                if attempt_count < MAX_TASK_ATTEMPTS:
                    task["status"] = "pending"
                    task["result"] = None
                    task["error"] = "任务结果不完整，准备重试"

                    logger.warning(
                        "Agent 子任务结果不完整，准备重试 "
                        "user_id=%s task_id=%s attempt=%s max_attempts=%s",
                        user_id,
                        task["task_id"],
                        attempt_count,
                        MAX_TASK_ATTEMPTS,
                    )
                #第二次仍然不完整：标记未完成
                else:
                    task["status"] = "incomplete"
                    task["error"] = "达到最大尝试次数，任务仍未完整"
            else:
                task["status"] = "succeeded"
                task["error"] = None

            logger.info(
                "Agent 子任务结束 user_id=%s task_id=%s status=%s "
                "attempt=%s iterations_used=%s tool_calls=%s answer_chars=%s",
                user_id,
                task["task_id"],
                task["status"],
                attempt_count,
                outcome.get("iterations_used", 0),
                ",".join(outcome.get("tool_calls", [])),
                len(outcome.get("answer", "")),
            )
            await save_agent_task_snapshot(
                db=db,
                run_id=run_id,
                task=task,
            )
    return [
        task_by_id[task["task_id"]]
        for task in tasks
    ]
































