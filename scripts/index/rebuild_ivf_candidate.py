#手动运行的IVF候选索引构建脚本：从数据库读取全部有效chunk->达到门槛才继续->城城所有chunk的向量->构建IVF候选索引->另存成带时间戳的文件
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
import asyncio

from sqlalchemy import select,func
from app.db.database import AsyncSessionLocal#创建异步数据库会话，用来读PostgreSQL
from app.model.document import Document,DocumentChunk,DocumentStatus
import logging
from datetime import datetime,timezone
from time import perf_counter

from app.config import settings
from app.utils.embedding import batch_get_embeddings
from app.vectorstore.faiss_db import vector_store
import hashlib
import json
from app.vectorstore.index_registry import VERSIONS_ROOT,write_version_manifest,validate_version_artifacts
from app.vectorstore.index_registry import compute_corpus_fingerprint

#加一个数据库计数预检查：现在数据库里面count，没达到门槛就直接退出更省内存
#只让PostgerSQL数行数，不会把教材正文读到python内存里
async def count_active_chunks()->int:
    stmt=(
        select(func.count(DocumentChunk.id))
        .join(Document,DocumentChunk.document_id==Document.id)
        .where(Document.status==DocumentStatus.COMPLETED)
    )

    async with AsyncSessionLocal() as db:
        result=await db.execute(stmt)
        return result.scalar_one()


async def load_active_corpus()->list[dict]:
    """读取已完成教材的chunk，组装FAISS所需文本和metadata"""
    stmt=(
        select(DocumentChunk,Document)
        .join(Document,DocumentChunk.document_id==Document.id)
        .where(Document.status==DocumentStatus.COMPLETED)
        .order_by(Document.id,DocumentChunk.chunk_index)
    )#查询已完成的某个教材chunk，以及该chunk所属的教材
     #先按教材排序，再按教材内部的chunk顺序排队

    async with AsyncSessionLocal() as db:
        #每个row有两个对象，一个chunk一个Document
        rows=(await db.execute(stmt)).all()

    corpus=[]

    for chunk,document in rows:
        if chunk.vector_id is None:
            raise RuntimeError(
                 f"已完成教材的 chunk 缺少 vector_id，chunk_id={chunk.id}"
            )

        if chunk.vector_id != chunk.id:
            raise RuntimeError(
                f"chunk_id 与 vector_id 不一致："
                f"chunk_id={chunk.id}, vector_id={chunk.vector_id}"
            )

        corpus.append({
            "chunk_id":chunk.id,
            "text":chunk.content,
            "page":chunk.page,
            "source":document.filename,
            "document_id":document.document_id,
            "user_id":document.user_id,
        })
    return corpus


async def main():
    started_at = perf_counter()#记录一个适合测耗时的起点
    corpus_count = await count_active_chunks()

    min_vectors = settings.settings.faiss_ivf_min_vectors#从配置中读取IVF构建门槛
    if corpus_count < min_vectors:
        print(
            f"当前有 {corpus_count} 个 chunk，"
            f"未达到 IVF 构建门槛 {min_vectors}，暂不构建。"
        )
        return
    corpus = await load_active_corpus()  # 从PostgreSQL读取所有已完成教材的chunk
    if len(corpus)!=corpus_count:
        raise RuntimeError(
            f"数据库计数与读取数量不一致：{corpus_count}!={len(corpus)}"
        )
    print(f"开始构建 IVF 候选索引，语料 chunk 数：{corpus_count}")

    try:
        texts = [item["text"] for item in corpus]#取chunk
        embeddings = batch_get_embeddings(texts)#批量embedding

        candidate = vector_store.build_ivf_candidate(
            embeddings=embeddings,
            metadata=corpus,
            nlist=settings.settings.faiss_ivf_nlist,
            min_vectors=min_vectors,
        )

        if not candidate.index.is_trained:
            raise RuntimeError("IVF候选索引尚未训练完成")

        if candidate.index.ntotal !=corpus_count:
            raise RuntimeError(
                f"候选索引向量数不一致"
                f"期望{corpus_count}，实际{candidate.index.ntotal}"
            )

        if len(candidate.metadata) !=corpus_count:
            raise RuntimeError(
                f"候选索引metadata数量不一致"
                f"期望{corpus_count}，实际{len(candidate.metadata)}"
            )

        version_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")#20261207_153000_123456这次的索引版本id
        version_dir = VERSIONS_ROOT / version_id#创建新版本目录
        version_dir.mkdir(parents=True, exist_ok=False)

        candidate_path = version_dir / "index"
        candidate.save(str(candidate_path))

        fingerprint_payload = json.dumps(
            corpus,#这次拿来建索引的chunk列表
            ensure_ascii=False,
            sort_keys=True,#固定每个字典内字段的排列顺序，避免因顺序不同产生不同版本
            separators=(",", ":"),#去掉json中多余空格，让生成的文本形式更固定
        )
        #指纹只用于比较:两份语料内容相同且序列化顺序一致时，指纹应相同；内容有变化时，指纹通常会变化
        #把整个copus放进指纹，text、chunkid之外的字段变化也可能改变指纹
        corpus_fingerprint = compute_corpus_fingerprint(corpus)#计算出固定长度的十六进制摘要字符串，作为指纹

        #组装manifest
        manifest = {
            "schema_version": 1,#manifest的JSON格式版本
            "version_id": version_id,#必须和版本目录名一致
            "index_type": "ivf",
            "index_base": "index",
            "vector_count": candidate.index.ntotal,
            "metadata_count": len(candidate.metadata),
            "chunk_count": len(corpus),
            "corpus_fingerprint": corpus_fingerprint,
            "embedding_model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
            "built_at": datetime.now(timezone.utc).isoformat(),
            "nlist": settings.settings.faiss_ivf_nlist,
            "nprobe": settings.settings.faiss_ivf_nprobe,
        }

        #请求写入manifest
        manifest_path = write_version_manifest(version_id, manifest)
        validated_manifest=validate_version_artifacts(version_id)
        print(f"候选索引校验通过：{validated_manifest['version_id']}")
        print(f"IVF 候选版本目录：{version_dir}")
        print(f"manifest：{manifest_path}")

        elapsed = perf_counter() - started_at
        print(
            f"IVF 候选索引已保存：{candidate_path}，"
            f"向量数：{candidate.index.ntotal}，耗时：{elapsed:.1f} 秒"
        )
    except Exception:
        logging.exception("构建 IVF 候选索引失败")
        raise


if __name__ == "__main__":
    asyncio.run(main())
