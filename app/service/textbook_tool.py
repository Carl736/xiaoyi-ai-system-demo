# app/service/textbook_tool.py
import logging
import time
from typing import Optional,List,Dict,Any
from sqlalchemy import select
from app.utils.embedding import get_embedding
from app.vectorstore.faiss_db import vector_store
from sqlalchemy.ext.asyncio import AsyncSession
from app.service.document_service import (
    get_document_by_document_id,
    get_user_documents,
    get_user_documents_by_document_ids,
)
from app.model.document import Document, DocumentChunk, DocumentStatus
from app.vectorstore.BM25_db import bm25_store,rrf_fuse
from app.vectorstore.reranker import rerank_candidates

logger = logging.getLogger(__name__)
SIMILARITY_THRESHOLD=0.25


def _document_summary(document: Document) -> Dict[str, Any]:
    """返回给 Agent 的教材摘要，不暴露服务器本地文件路径。"""
    status = document.status.value if hasattr(document.status, "value") else str(document.status)
    return {
        "document_id": document.document_id,
        "filename": document.filename,
        "status": status,
        "total_pages": document.total_pages,
        "total_chunks": document.total_chunks,
        "created_at": document.created_at.isoformat() if document.created_at else None,
    }


async def list_user_textbooks(
        user_id: int,
        db: AsyncSession,
) -> Dict[str, Any]:
    """列出当前用户自己的教材及处理状态。"""
    documents = await get_user_documents(db=db, user_id=user_id)
    return {
        "count": len(documents),
        "textbooks": [_document_summary(document) for document in documents],
    }


async def get_textbook_info(
        user_id: int,
        db: AsyncSession,
        document_id: Optional[str] = None,
        allowed_document_ids: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """按当前用户和请求范围查询教材元信息。"""
    if document_id:
        if allowed_document_ids and document_id not in allowed_document_ids:
            raise PermissionError("请求范围不包含这本教材")
        document = await get_document_by_document_id(
            db=db,
            user_id=user_id,
            document_uuid=document_id,
        )
        documents = [document] if document else []
    elif allowed_document_ids:
        documents = await get_user_documents_by_document_ids(
            db=db,
            user_id=user_id,
            document_ids=allowed_document_ids,
        )
        if len(documents) != len(set(allowed_document_ids)):
            raise PermissionError("请求范围中包含当前用户无权访问的教材")
    else:
        documents = await get_user_documents(db=db, user_id=user_id)
        if len(documents) > 1:
            raise ValueError("请指定 document_id，明确要查看哪本教材")

    if not documents:
        return {"success": False, "error": "textbook_not_found", "textbooks": []}
    return {
        "success": True,
        "count": len(documents),
        "textbooks": [_document_summary(document) for document in documents],
    }


async def get_textbook_page(
        page: int,
        user_id: int,
        db: AsyncSession,
        document_id: Optional[str] = None,
        allowed_document_ids: Optional[List[str]] = None,
        limit: int = 10,
) -> Dict[str, Any]:
    """按 PDF 页码读取 PostgreSQL 中保存的原文 chunk，最多返回 limit 条。"""
    if page < 1:
        raise ValueError("page 必须从 1 开始")
    if limit < 1 or limit > 10:
        raise ValueError("limit 必须在 1 到 10 之间")

    if document_id:
        if allowed_document_ids and document_id not in allowed_document_ids:
            raise PermissionError("请求范围不包含这本教材")
        document = await get_document_by_document_id(
            db=db,
            user_id=user_id,
            document_uuid=document_id,
        )
        documents = [document] if document else []
    elif allowed_document_ids:
        documents = await get_user_documents_by_document_ids(
            db=db,
            user_id=user_id,
            document_ids=allowed_document_ids,
        )
        if len(documents) != len(set(allowed_document_ids)):
            raise PermissionError("请求范围中包含当前用户无权访问的教材")
    else:
        documents = await get_user_documents(db=db, user_id=user_id)
        if len(documents) != 1:
            raise ValueError("请先选择一本教材，并提供它的 document_id")

    if not documents:
        return {"success": False, "error": "textbook_not_found", "page": page, "textbooks": []}
    if len(documents) > 10:
        raise ValueError("一次最多跨 10 本教材查页，请先缩小教材范围")

    textbooks = []
    remaining = limit
    for index, document in enumerate(documents):
        if remaining <= 0:
            break
        status = document.status.value if hasattr(document.status, "value") else str(document.status)
        if status != DocumentStatus.COMPLETED.value:
            textbooks.append({
                "document_id": document.document_id,
                "filename": document.filename,
                "status": status,
                "chunks": [],
            })
            continue

        per_document_limit = max(1, remaining // (len(documents) - index))
        stmt = (
            select(DocumentChunk)
            .where(
                DocumentChunk.document_id == document.id,
                DocumentChunk.page == page,
            )
            .order_by(DocumentChunk.chunk_index)
            .limit(per_document_limit)
        )
        result = await db.execute(stmt)
        chunks = result.scalars().all()
        remaining -= len(chunks)
        textbooks.append({
            "document_id": document.document_id,
            "filename": document.filename,
            "chunk_count": len(chunks),
            "chunks": [
                {
                    "chunk_id": chunk.id,
                    "chunk_index": chunk.chunk_index,
                    "page": chunk.page,
                    "text": chunk.content,
                }
                for chunk in chunks
            ],
        })

    return {
        "success": True,
        "page": page,
        "chunk_limit": limit,
        "textbooks": textbooks,
    }

async def textbook_search(
        question:str,
        user_id:int,
        db:AsyncSession,
        document_ids:Optional[List[str]]=None,
        top_k:int=3,
        threshold:float=SIMILARITY_THRESHOLD,
):
    """
        教材检索工具

        功能：
        0.权限验证
        1. 将用户问题转换为向量
        2. 从 FAISS 中搜索相似教材内容
        3. 根据 user_id 和 document_ids 进行过滤
        4. 返回教材片段
        """

    total_started = time.perf_counter()
    stage_ms = {
        "permission": 0.0,
        "embedding": 0.0,
        "vector": 0.0,
        "bm25": 0.0,
        "rrf": 0.0,
        "rerank": 0.0,
    }
    document_count = 0
    vector_count = 0
    bm25_count = 0
    fused_count = 0
    returned_count = 0
    outcome = "ok"

    try:
        # 权限验证
        if document_ids:
            phase_started = time.perf_counter()
            try:
                documents = await get_user_documents_by_document_ids(
                    db=db,
                    user_id=user_id,
                    document_ids=document_ids,
                )
                document_count = len(documents)

                found_ids = {
                    document.document_id
                    for document in documents
                }
                requested_ids = set(document_ids)

                if found_ids != requested_ids:
                    unauthorized_ids = requested_ids - found_ids
                    raise PermissionError(
                        f"无权访问教材：{unauthorized_ids}"
                    )
            finally:
                stage_ms["permission"] = (
                    time.perf_counter() - phase_started
                ) * 1000

        # 问题转向量
        phase_started = time.perf_counter()
        try:
            query_vector = get_embedding(question)
        finally:
            stage_ms["embedding"] = (
                time.perf_counter() - phase_started
            ) * 1000

        candidate_k = max(10, top_k)

        # 向量检索；计时包含 FAISS 调用和 metadata 过滤处理
        phase_started = time.perf_counter()
        try:
            docs = vector_store.search(
                query_vector=query_vector,
                top_k=candidate_k,
                user_id=user_id,
                document_ids=document_ids,
                threshold=threshold,
            )
            vector_count = len(docs)
        finally:
            stage_ms["vector"] = (
                time.perf_counter() - phase_started
            ) * 1000

        # BM25 关键词检索
        phase_started = time.perf_counter()
        try:
            bm25_docs = bm25_store.search(
                question=question,
                user_id=user_id,
                document_ids=document_ids,
                top_k=candidate_k,
            )
            bm25_count = len(bm25_docs)
        finally:
            stage_ms["bm25"] = (
                time.perf_counter() - phase_started
            ) * 1000

        if not docs and not bm25_docs:
            return []

        # RRF 合并两路候选
        phase_started = time.perf_counter()
        try:
            fused_docs = rrf_fuse(
                vector_results=docs,
                bm25_results=bm25_docs,
                top_k=candidate_k,
            )
            fused_count = len(fused_docs)
        finally:
            stage_ms["rrf"] = (
                time.perf_counter() - phase_started
            ) * 1000

        # BGE CrossEncoder 重排
        phase_started = time.perf_counter()
        try:
            reranked_docs = await rerank_candidates(
                question=question,
                candidates=fused_docs,
                top_k=top_k,
            )
            returned_count = len(reranked_docs)
        finally:
            stage_ms["rerank"] = (
                time.perf_counter() - phase_started
            ) * 1000

        results = []
        for doc in reranked_docs:
            results.append({
                "chunk_id": doc.get("chunk_id"),
                "text": doc["text"],
                "page": doc["page"],
                "source": doc.get("source"),
                "document_id": doc.get("document_id"),
                "score": doc.get("rrf_score"),
                "rerank_score": doc.get("rerank_score"),
            })

        return results
    except BaseException as error:
        outcome = type(error).__name__
        raise
    finally:
        logger.info(
            "教材检索分段耗时 user_id=%s total_ms=%.1f "
            "permission_ms=%.1f embedding_ms=%.1f vector_ms=%.1f "
            "bm25_ms=%.1f rrf_ms=%.1f rerank_wait_ms=%.1f "
            "documents=%s vector_candidates=%s bm25_candidates=%s "
            "fused_candidates=%s returned=%s outcome=%s",
            user_id,
            (time.perf_counter() - total_started) * 1000,
            stage_ms["permission"],
            stage_ms["embedding"],
            stage_ms["vector"],
            stage_ms["bm25"],
            stage_ms["rrf"],
            stage_ms["rerank"],
            document_count,
            vector_count,
            bm25_count,
            fused_count,
            returned_count,
            outcome,
        )
