from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.model.ingestion_job import (
    DocumentIngestionJob,
    IngestionJobStatus,
)

async def create_ingestion_job(
        db:AsyncSession,
        job_id:str,
        user_id:int,
        filename:str,
        filepath:str,
)->DocumentIngestionJob:
    """创建一条待处理的教材任务记录。"""
    job=DocumentIngestionJob(
        job_id=job_id,
        user_id=user_id,
        filename=filename,
        filepath=filepath,
        status=IngestionJobStatus.PENDING,
        stage="queued",
    )

    db.add(job)
    await db.commit()
    await db.refresh(job)

    return job

async def get_ingestion_job_for_user(
        db:AsyncSession,
        job_id:str,
        user_id:int,
)->Optional[DocumentIngestionJob]:
    """只查询当前用户自己的任务，避免用job_id查看别人的上传状态。"""
    statement=select(DocumentIngestionJob).where(
        DocumentIngestionJob.job_id==job_id,
        DocumentIngestionJob.user_id==user_id
    )
    result=await db.execute(statement)
    return result.scalar_one_or_none()