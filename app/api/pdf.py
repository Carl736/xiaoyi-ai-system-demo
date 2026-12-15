from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.database import get_db
from app.service.user_service import get_current_user
from app.service.answer_cache import invalidate_user_answer_cache
from app.service.index_version_service import prepare_current_index_version, restore_active_index,activate_index_version
from app.service.pdf_service import (
    save_uploaded_pdf,
    process_pdf
)

#创建路由
router = APIRouter(
    prefix="/api/upload",#所有接口路径前面自动加上 /api/upload
    tags=["PDF"] # 在 Swagger 文档里归类为 "PDF" 组
)


# 最大上传文件大小：20MB
MAX_FILE_SIZE = 20 * 1024 * 1024


@router.post("/pdf")
async def upload_pdf(
    file: UploadFile = File(...),
    user_id: int = Depends(get_current_user),
    db:AsyncSession=Depends(get_db)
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

    try:

        result = await process_pdf(
            db=db,
            file_path=str(file_path),
            original_filename=file.filename,
            user_id=user_id,
        )

    except ValueError as e:

        raise HTTPException(
            status_code=400,
            detail=str(e)
        )

    except Exception as e:

        print(f"PDF 处理失败：{e}")

        raise HTTPException(
            status_code=500,
            detail="PDF 处理失败，请检查服务器日志"
        )

    #提交数据库之前的工作：用当前内存中的FAISS和metadata保存一个候选版本，并返回他的版本号
    try:
        version_id = prepare_current_index_version()
        await db.commit()
    #数据库提交前发生异常
    except Exception:
        await db.rollback()#撤销尚未提交的数据库事务
        restore_active_index()#从当前活动版本重新加载metadata，并重建BM25，清掉失败上传留下的缓存影响
        raise
    #数据库已经提交：无论新索引能否激活，都要清理用户旧答案缓存
    await invalidate_user_answer_cache(user_id)

    #尝试激活候选版本
    try:
        activate_index_version(version_id)#先确认版本文件有效->更新磁盘上的活动版本指针->让当前FastAPI进程的FAISS，bm25加载该版本
    except Exception as activation_error:
        print(
            f"索引版本激活失败：version_id={version_id}，"
            f"异常类型={type(activation_error).__name__}"
        )
        try:
            #活动指针仍指向旧版时，把当前进程的FAISS，BM25恢复到旧版
            restore_active_index()
        except Exception as restore_error:
            print(
                f"索引激活失败，恢复旧索引也失败："
                f"{type(restore_error).__name__}"
            )
            raise HTTPException(
                status_code=500,
                detail=(
                    "教材数据已提交，但索引激活和旧索引恢复均失败；"
                    f"请重启服务并检查索引版本，待激活版本：{version_id}"
                ),
            ) from restore_error
        raise HTTPException(
            status_code=503,
            detail=(
                "教材数据已提交，但新索引激活失败，旧索引已恢复；"
                f"不要重复上传，待激活版本：{version_id}"
            )
        ) from activation_error
    print(f"检索索引已保存为新版本：{version_id}")

    return {
        "message": "PDF 上传并处理成功",
        "data": result
    }
