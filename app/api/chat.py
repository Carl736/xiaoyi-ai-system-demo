import json

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.schemas.chat_schema import Question
from app.service.user_service import get_current_user
from app.model.user import User
from app.service import chat_service
from app.service.memory_service import get_chat_history
from app.service.agent_run_service import (
    AgentRunConflictError,
    get_agent_run_for_user,
    list_agent_runs_for_user,
)


router = APIRouter(
    prefix="/api/chat",
    tags=["chat"]
)


@router.post("/ask")
async def ask(
    question: Question,
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    answer, run_id = await chat_service.ask_question(
        question=question.text,
        db=db,
        user_id=user_id,
        document_ids=question.document_ids,
    )

    await chat_service.save_chat(
        db=db,
        user_id=user_id,
        question=question.text,
        answer=answer
    )

    return {
        "question": question.text,
        "answer": answer,
        "run_id": run_id,
    }


@router.get("/runs")
async def list_agent_runs(
    limit: int = Query(default=20, ge=1, le=100),
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """列出当前用户最近的 Agent 运行，便于找到中断任务的 run_id。"""
    run_records = await list_agent_runs_for_user(
        db=db,
        user_id=user_id,
        limit=limit,
    )

    return [
        {
            "run_id": run.run_id,
            "question": run.original_question,
            "status": run.status.value,
            "task_count": run.task_count,
            "error_message": run.error_message,
            "created_at": run.created_at,
            "updated_at": run.updated_at,
        }
        for run in run_records
    ]


@router.get("/runs/{run_id}")
async def get_agent_run_status(
    run_id: str,
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询当前用户自己的 Agent 运行和子任务状态。"""
    result = await get_agent_run_for_user(
        db=db,
        run_id=run_id,
        user_id=user_id,
    )

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Agent 运行记录不存在",
        )

    run_record, task_records = result

    def decode_json(value: str | None, fallback):
        if not value:
            return fallback
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return fallback

    return {
        "run_id": run_record.run_id,
        "question": run_record.original_question,
        "document_ids": decode_json(run_record.document_ids_json, []),
        "status": run_record.status.value,
        "task_count": run_record.task_count,
        "error_message": run_record.error_message,
        "created_at": run_record.created_at,
        "updated_at": run_record.updated_at,
        "tasks": [
            {
                "task_id": task.task_id,
                "task_order": task.task_order,
                "question": task.question,
                "depends_on": decode_json(task.depends_on_json, []),
                "tool_hints": decode_json(task.tool_hints_json, []),
                "agent_role": task.agent_role,
                "status": task.status.value,
                "attempt_count": task.attempt_count,
                "result": decode_json(task.result_json, None),
                "last_result": decode_json(task.last_result_json, None),
                "error_message": task.error_message,
            }
            for task in task_records
        ],
    }


@router.post("/runs/{run_id}/resume")
async def resume_agent_run(
    run_id: str,
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """恢复未完成任务；成功任务会复用已保存结果。"""
    try:
        result = await chat_service.resume_agent_run(
            db=db,
            user_id=user_id,
            run_id=run_id,
        )
    except AgentRunConflictError as error:
        raise HTTPException(
            status_code=409,
            detail=str(error),
        ) from error

    if result is None:
        raise HTTPException(
            status_code=404,
            detail="Agent 运行记录不存在",
        )

    await chat_service.save_chat(
        db=db,
        user_id=user_id,
        question=result["question"],
        answer=result["answer"],
    )

    return result


@router.get("/history")
async def history(
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    history = await get_chat_history(
        user_id,
        db
    )

    return history
