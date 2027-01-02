#把Agent计划器和任务调度器里的运行状态，保存到agent_run  agent_task_run两张数据库表中，方便后续追踪
#恢复、或给前端展示
import json
from typing import Any,Dict,List,Optional,Tuple

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.model.agent_run import (
    AgentRun,
    AgentRunStatus,
    AgentTaskStatus,
    AgentTaskRun,
)


class AgentRunConflictError(RuntimeError):
    """运行记录当前状态不允许重复恢复。"""

#把列表或字典变成可存的文本
#_开头表示私有辅助函数
def _json_text(value:Any)->Optional[str]:
    """把Python数据转换成数据库中的JSON字符串"""
    if value is None:
        return None
    return json.dumps(value,ensure_ascii=False)


#保存总记录和整份初始计划
async def create_agent_run(
        db:AsyncSession,
        run_id:str,
        user_id:int,
        original_question:str,
        document_ids:Optional[List[str]],
        tasks:List[Dict[str,Any]],
)->AgentRun:
    """创建一次Agent运行记录，并把计划中的子任务一起存下来"""
    run_record=AgentRun(
        run_id=run_id,
        user_id=user_id,
        original_question=original_question,
        document_ids_json=_json_text(document_ids or []),
        status=AgentRunStatus.PENDING,
        task_count=len(tasks),
    )
    task_records=[]

    #准备一个列表，之后放入ORM的子任务对象
    for task_order, task in enumerate(tasks):
        task_records.append(
            AgentTaskRun(
                run_id=run_id,
                task_id=task["task_id"],
                task_order=task_order,
                question=task["question"],
                depends_on_json=_json_text(
                    task.get("depends_on", [])
                ),
                tool_hints_json=_json_text(
                    task.get("tool_hints", [])
                ),
                agent_role=task.get("agent_role", "general"),
                status=AgentTaskStatus(
                    task.get("status", "pending")
                ),
                attempt_count=task.get("attempt_count", 0),
                result_json=_json_text(task.get("result")),
                last_result_json=_json_text(
                    task.get("last_result")
                ),
                error_message=task.get("error"),
            )
        )

    # 先收齐全部子任务，再和总运行记录一起提交。
    try:
        db.add(run_record)
        db.add_all(task_records)
        await db.commit()
        await db.refresh(run_record)
    except Exception:
        await db.rollback()
        raise

    return run_record

async def save_agent_task_snapshot(
        db:AsyncSession,
        run_id:str,
        task:Dict[str,Any],
)->AgentTaskRun:
    """把runner中一项子任务的最新状态更新到数据库。"""

    statement=select(AgentTaskRun).where(
        AgentTaskRun.run_id==run_id,
        AgentTaskRun.task_id==task["task_id"],
    )

    result=await db.execute(statement)
    task_record=result.scalar_one_or_none()

    if task_record is None:
        raise LookupError(
            f"数据库中找不到任务记录：{run_id}/{task['task_id']}"
        )
    task_record.status=AgentTaskStatus(task["status"])
    task_record.attempt_count = task.get("attempt_count", 0)
    task_record.result_json = _json_text(task.get("result"))
    task_record.last_result_json = _json_text(
        task.get("last_result")
    )
    task_record.error_message = task.get("error")

    await db.commit()
    await db.refresh(task_record)

    return task_record

async def update_agent_run_status(
    db: AsyncSession,
    run_id: str,
    user_id: int,
    status: AgentRunStatus,
    error_message: Optional[str] = None,
) -> AgentRun:
    """更新整次 Agent 运行的状态。"""

    statement = select(AgentRun).where(
        AgentRun.run_id == run_id,
        AgentRun.user_id == user_id,
    )

    result = await db.execute(statement)
    run_record = result.scalar_one_or_none()

    if run_record is None:
        raise LookupError(f"找不到 Agent 运行记录：{run_id}")

    run_record.status = status
    run_record.error_message = error_message

    await db.commit()
    await db.refresh(run_record)

    return run_record

async def get_agent_run_for_user(
    db: AsyncSession,
    run_id: str,
    user_id: int,
) -> Optional[Tuple[AgentRun, List[AgentTaskRun]]]:
    """只读取当前用户自己的运行记录及其子任务。"""

    run_statement = select(AgentRun).where(
        AgentRun.run_id == run_id,
        AgentRun.user_id == user_id,
    )

    run_result = await db.execute(run_statement)
    run_record = run_result.scalar_one_or_none()

    if run_record is None:
        return None

    tasks_statement = (
        select(AgentTaskRun)
        .where(AgentTaskRun.run_id == run_id)
        .order_by(AgentTaskRun.task_order)
    )

    tasks_result = await db.execute(tasks_statement)
    task_records = list(tasks_result.scalars().all())

    return run_record, task_records


async def list_agent_runs_for_user(
    db: AsyncSession,
    user_id: int,
    limit: int = 20,
) -> List[AgentRun]:
    """按创建时间倒序列出当前用户最近的 Agent 运行。"""
    statement = (
        select(AgentRun)
        .where(AgentRun.user_id == user_id)
        .order_by(AgentRun.created_at.desc())
        .limit(limit)
    )

    result = await db.execute(statement)
    return list(result.scalars().all())


async def prepare_agent_run_for_resume(
    db: AsyncSession,
    run_id: str,
    user_id: int,
) -> Optional[Tuple[AgentRun, List[AgentTaskRun]]]:
    """原子领取一次可恢复运行，并重置未成功任务的本轮尝试状态。"""
    existing = await get_agent_run_for_user(
        db=db,
        run_id=run_id,
        user_id=user_id,
    )

    if existing is None:
        return None

    run_record, _ = existing

    if run_record.status == AgentRunStatus.RUNNING:
        raise AgentRunConflictError("这次 Agent 运行当前正在执行")

    if run_record.status == AgentRunStatus.COMPLETED:
        raise AgentRunConflictError("已完成的 Agent 运行不能恢复")

    # 条件更新相当于领取锁：并发请求中只允许一个请求把当前状态改成 running。
    claim_result = await db.execute(
        update(AgentRun)
        .where(
            AgentRun.run_id == run_id,
            AgentRun.user_id == user_id,
            AgentRun.status == run_record.status,
        )
        .values(
            status=AgentRunStatus.RUNNING,
            error_message=None,
        )
    )

    if claim_result.rowcount != 1:
        await db.rollback()
        raise AgentRunConflictError("运行状态刚刚发生变化，请刷新状态后重试")

    tasks_statement = (
        select(AgentTaskRun)
        .where(AgentTaskRun.run_id == run_id)
        .order_by(AgentTaskRun.task_order)
    )
    tasks_result = await db.execute(tasks_statement)
    task_records = list(tasks_result.scalars().all())

    # 已成功任务保留答案；其他任务从 pending 重新进入调度。
    for task_record in task_records:
        if task_record.status != AgentTaskStatus.SUCCEEDED:
            task_record.status = AgentTaskStatus.PENDING
            task_record.attempt_count = 0
            task_record.result_json = None
            task_record.error_message = None

    await db.commit()
    await db.refresh(run_record)

    return run_record, task_records


async def recover_interrupted_agent_runs(db: AsyncSession) -> int:
    """应用启动时把上次进程遗留的 running 运行标成可恢复。"""
    runs_result = await db.execute(
        select(AgentRun).where(
            AgentRun.status == AgentRunStatus.RUNNING
        )
    )
    running_records = list(runs_result.scalars().all())

    for run_record in running_records:
        tasks_result = await db.execute(
            select(AgentTaskRun).where(
                AgentTaskRun.run_id == run_record.run_id
            )
        )

        for task_record in tasks_result.scalars().all():
            if task_record.status == AgentTaskStatus.RUNNING:
                task_record.status = AgentTaskStatus.PENDING
                task_record.error_message = "服务重启时任务中断，可恢复执行"

        run_record.status = AgentRunStatus.PARTIAL
        run_record.error_message = "服务重启时运行中断，可通过 run_id 恢复"

    if running_records:
        await db.commit()

    return len(running_records)








































