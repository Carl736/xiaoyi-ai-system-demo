import logging

from app.db.database import AsyncSessionLocal
from app.model.ingestion_job import IngestionJobStatus
from app.service.answer_cache import invalidate_user_answer_cache
from app.service.index_version_service import (
    activate_index_version,
    prepare_current_index_version,
    restore_active_index,
)
from app.service.ingestion_job_service import get_ingestion_job_for_user
from app.service.pdf_service import process_pdf


logger = logging.getLogger(__name__)

#后台执行器
async def run_ingestion_job(job_id:str,user_id:int)->None:
    """在后台处理教材，并持续更新对应的job状态。"""

    #这个worker用独立的数据库会话，避免依赖上传请求结束后就关闭的db
    async with AsyncSessionLocal() as db:
        job=await get_ingestion_job_for_user(
            db=db,
            job_id=job_id,
            user_id=user_id,
        )

        if job is None:
            logger.error(
                "教材任务不存在 user_id=%s job_id=%s",
                user_id,
                job_id,
            )
            return

        #防止同一个job被重复安排时执行两次
        if job.status!=IngestionJobStatus.PENDING:
            logger.warning(
                "跳过非待处理教材任务 user_id=%s job_id=%s status=%s",
                user_id,
                job_id,
                job.status.value,
            )
            return

        filename=job.filename
        filepath=job.filepath

        job.status=IngestionJobStatus.PROCESSING
        job.stage="processing_pdf"
        job.error_message=None
        await db.commit()

        try:
            result=await process_pdf(
                db=db,
                file_path=filepath,
                original_filename=filename,
                user_id=user_id,
            )

            job.document_id = result["document_id"]
            job.total_pages = result["pages"]
            job.total_chunks = result["chunks"]
            job.ocr_pages = result.get("ocr_pages", 0)
            job.visual_pages = result.get("visual_pages", 0)
            job.stage = "preparing_index"
            await db.commit()

            version_id=prepare_current_index_version()
            await db.commit()

            await invalidate_user_answer_cache(user_id)

            job.stage = "activating_index"
            await db.commit()

            activate_index_version(version_id)

            job.status = IngestionJobStatus.COMPLETED
            job.stage = "completed"
            job.error_message = None
            await db.commit()

            logger.info(
                "教材任务完成 user_id=%s job_id=%s document_id=%s "
                "pages=%s chunks=%s",
                user_id,
                job_id,
                job.document_id,
                job.total_pages,
                job.total_chunks,
            )

        except Exception as error:
            await db.rollback()

            try:
                restore_active_index()
            except Exception:
                logger.exception(
                    "教材任务失败后恢复活动索引也失败 "
                    "user_id=%s job_id=%s",
                    user_id,
                    job_id,
                )

            failed_job = await get_ingestion_job_for_user(
                db=db,
                job_id=job_id,
                user_id=user_id,
            )

            if failed_job is not None:
                failed_job.status = IngestionJobStatus.FAILED
                failed_job.stage = "failed"
                failed_job.error_message = (
                                               f"{type(error).__name__}: {error}"
                                           )[:2000]
                await db.commit()

            logger.exception(
                "教材任务处理失败 user_id=%s job_id=%s",
                user_id,
                job_id,
            )
























