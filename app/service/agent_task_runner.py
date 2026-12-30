#任务调度器：按任务依赖分批执行
import asyncio
import logging
import time
from typing import Any,Awaitable,Callable,Dict,List,Optional
from app.db.database import AsyncSessionLocal

logger = logging.getLogger(__name__)

MAX_PARALLEL_SUBTASKS=3 #并发上限和worker类型：最多同时跑三道子任务

AgentTaskWorker=Callable[...,Awaitable[Dict[str,Any]]]


async def run_one_planned_task(
        task:Dict[str,Any],
        task_by_id:Dict[str,Dict[str,Any]],
        user_id:int,
        document_ids:Optional[List[str]],
        worker:AgentTaskWorker,
        semaphore:asyncio.Semaphore,
)->Dict[str,Any]:
    """执行一个已经就绪的任务，并把前置任务结果交给他"""
    task_started = time.perf_counter()
    semaphore_wait_ms = 0.0
    worker_ms = 0.0
    dependency_sections=[]

    for dependency_id in task["depends_on"]:
        dependency=task_by_id[dependency_id]
        dependency_result=dependency.get("result") or {}
        dependency_answer=dependency_result.get("answer" ,"")

        dependency_sections.append(
            f"前置任务{dependency_id}:{dependency['question']}\n"
            f"前置任务结果：{dependency_answer}"
        )

    full_question=task["question"]

    if dependency_sections:
        full_question += (
                "\n\n请结合以下已完成的前置任务结果回答：\n"
                + "\n\n".join(dependency_sections)
        )

    semaphore_started = time.perf_counter()
    try:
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
                    )
                finally:
                    worker_ms = (time.perf_counter() - worker_started) * 1000
    finally:
        logger.info(
            "Agent 子任务耗时 user_id=%s task_id=%s "
            "semaphore_wait_ms=%.1f worker_ms=%.1f total_ms=%.1f",
            user_id,
            task["task_id"],
            semaphore_wait_ms,
            worker_ms,
            (time.perf_counter() - task_started) * 1000,
        )
async def execute_task_plan(
        tasks:List[Dict[str,Any]],
        user_id:int,
        document_ids:Optional[List[str]],
        worker:AgentTaskWorker
)->List[Dict[str,Any]]:
    """按依赖关系分批执行任务，并返回每项任务的状态和结果"""

    #建立任务索引
    task_by_id={
        task["task_id"]:dict(task)
        for task in tasks
    }

    if len(task_by_id) != len(tasks):
        raise ValueError("任务计划中存在重复task_id")

    semaphore=asyncio.Semaphore(MAX_PARALLEL_SUBTASKS)

    #每轮找出还在等待的任务
    while True:
        pending_tasks=[
            task
            for task in task_by_id.values()
            if task["status"] == "pending"
        ]

        if not pending_tasks:
            break
        #前置任务失败或者没完成时，下游任务不能安全执行
        for task in pending_tasks:
            failed_dependencies = [
                dependency_id
                for dependency_id in task["depends_on"]
                if task_by_id[dependency_id]["status"] in {"failed", "incomplete", "blocked"}
            ]

            if failed_dependencies:
                task["status"]="blocked"
                task["error"]=(
                    "前置任务失败或未完成：" +",".join(failed_dependencies)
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
            task["status"]="running"

        #gather并发运行并收集各自结果
        outcomes=await asyncio.gather(
            *[
                run_one_planned_task(
                    task=task,
                    task_by_id=task_by_id,
                    user_id=user_id,
                    document_ids=document_ids,
                    worker=worker,
                    semaphore=semaphore
                )
                for task in current_batch
            ],
            return_exceptions=True#表示一项任务报错时，先把错误当做结果收集起来，其他任务也可以继续完成而不是整批中断
        )

        #把每个结果放回它所属的任务
        for task,outcome in zip(current_batch,outcomes):
            #抛异常的任务标记失败并记录错误
            if isinstance(outcome,asyncio.CancelledError):
                raise outcome

            if isinstance(outcome,BaseException):
                task["status"]="failed"
                task["error"]=(
                    f"{type(outcome).__name__}:{outcome}"
                )
                logger.error(
                    "Agent 子任务异常 user_id=%s task_id=%s "
                    "exception_type=%s error=%s",
                    user_id,
                    task["task_id"],
                    type(outcome).__name__,
                    str(outcome)[:300],
                )
                continue
            task["result"] = outcome
            if outcome.get("truncated", False):
                task["status"] = "incomplete"
            else:
                task["status"] = "succeeded"

            logger.info(
                "Agent 子任务结束 user_id=%s task_id=%s status=%s "
                "iterations_used=%s tool_calls=%s answer_chars=%s",
                user_id,
                task["task_id"],
                task["status"],
                outcome.get("iterations_used", 0),
                ",".join(outcome.get("tool_calls", [])),
                len(outcome.get("answer", "")),
            )

    return [
        task_by_id[task["task_id"]]
        for task in tasks
    ]
































