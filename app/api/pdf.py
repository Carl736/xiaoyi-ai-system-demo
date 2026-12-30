from pathlib import Path
from uuid import uuid4

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    HTTPException,
    UploadFile,
)
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.service.user_service import get_current_user
from app.service.ingestion_job_runner import run_ingestion_job
from app.service.ingestion_job_service import (
    create_ingestion_job,
    get_ingestion_job_for_user,
)
from app.service.pdf_service import save_uploaded_pdf
#创建路由
router = APIRouter(
    prefix="/api/upload",#所有接口路径前面自动加上 /api/upload
    tags=["PDF"] # 在 Swagger 文档里归类为 "PDF" 组
)


# 最大上传文件大小：20MB
MAX_FILE_SIZE = 20 * 1024 * 1024


@router.post("/pdf", status_code=202)
async def upload_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    上传 PDF 并建立知识库。
    """

    # ==========================================
    # 1. 检查文件名
    # ==========================================

    if not file.filename:
        raise HTTPException(
            status_code=400,
            detail="文件名不能为空"
        )

    suffix = Path(file.filename).suffix.lower()# 提取扩展名，如 ".pdf"，转小写

    if suffix != ".pdf":
        raise HTTPException(
            status_code=400,
            detail="只允许上传 PDF 文件"
        )

    # ==========================================
    # 2. 读取文件
    # ==========================================

    file_bytes = await file.read()#异步读取·整个文件到内存

    # ==========================================
    # 3. 文件大小限制
    # ==========================================

    if len(file_bytes) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="PDF 文件不能超过 20MB"
        )

    if not file_bytes:
        raise HTTPException(
            status_code=400,
            detail="上传文件为空"
        )

    # ==========================================
    # 4. 保存 PDF
    # ==========================================

    try:

        file_path = save_uploaded_pdf(
            file_bytes=file_bytes,
            original_filename=file.filename
        )

    except Exception as e:

        raise HTTPException(
            status_code=500,
            detail=f"保存 PDF 失败：{str(e)}"
        )
#截止到此只是把文件拷贝到硬盘，还没开始解析
    # ==========================================
    # 5. 处理 PDF
    #
    # 创建 Document
    # ↓
    # PDF 解析
    # ↓
    # Chunk
    # ↓
    # DocumentChunk
    # ↓
    # 获取 DocumentChunk.id
    # ↓
    # Embedding
    # ↓
    # FAISS
    # ==========================================

    job_id = str(uuid4())

    await create_ingestion_job(
        db=db,
        job_id=job_id,
        user_id=user_id,
        filename=file.filename,
        filepath=str(file_path),
    )

    background_tasks.add_task(
        run_ingestion_job,
        job_id,
        user_id,
    )

    return {
        "message": "PDF 已接收，正在后台处理。",
        "job_id": job_id,
        "status": "pending",
        "stage": "queued",
    }
@router.get("/jobs/{job_id}")
async def get_upload_job_status(
    job_id: str,
    user_id: int = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    job = await get_ingestion_job_for_user(
        db=db,
        job_id=job_id,
        user_id=user_id,
    )

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="任务不存在",
        )

    return {
        "job_id": job.job_id,
        "filename": job.filename,
        "status": job.status.value,
        "stage": job.stage,
        "document_id": job.document_id,
        "total_pages": job.total_pages,
        "total_chunks": job.total_chunks,
        "ocr_pages": job.ocr_pages,
        "visual_pages": job.visual_pages,
        "error_message": job.error_message,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }