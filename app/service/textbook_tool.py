# app/service/textbook_tool.py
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

    #权限验证
    if document_ids:
        #从Postsql中查询用户真正需要的教材
        documents=await get_user_documents_by_document_ids(
            db=db,
            user_id=user_id,
            document_ids=document_ids,
        )

        found_ids={
            document.document_id
            for document in documents
        }
        #用户请求访问的教材
        requested_ids=set(document_ids)

        #两者不一致，说明用户请求了没有权限访问的教材
        if found_ids!=requested_ids:
            unauthorized_ids=requested_ids-found_ids

            raise PermissionError(
                f"无权访问教材：{unauthorized_ids}"
            )
    #问题->向量
    query_vector=get_embedding(question)

    #2.FAISS检索
    candidate_k=max(10,top_k)

    docs=vector_store.search(
        query_vector=query_vector,
        top_k=candidate_k,
        user_id=user_id,
        document_ids=document_ids,
        threshold=threshold,
    )
    #bm25检索
    bm25_docs=bm25_store.search(
        question=question,
        user_id=user_id,
        document_ids=document_ids,
        top_k=candidate_k
    )
    #3没找到
    if not docs and not bm25_docs:
        return []
    #RRF把两路结果合并，最多保留candidate_k个候选
    fused_docs=rrf_fuse(
        vector_results=docs,
        bm25_results=bm25_docs,
        top_k=candidate_k,
    )

    #CrossEncoder对“问题-候选文本”重新打分，最后只给Agent top k条

    reranked_docs=await rerank_candidates(
        question=question,
        candidates=fused_docs,
        top_k=top_k,
    )

    results=[]
    for doc in reranked_docs:
        results.append({
            "chunk_id": doc.get("chunk_id"),
            "text": doc["text"],
            "page": doc["page"],
            "source": doc.get("source"),
            "document_id": doc.get("document_id"),
            "score": doc.get("rrf_score"),
            "rerank_score":doc.get("rerank_score")
        })

    return results
