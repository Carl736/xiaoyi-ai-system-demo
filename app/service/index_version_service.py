from datetime import datetime, timezone

import faiss
from app.config.settings import settings
from app.vectorstore.faiss_db import vector_store
from app.vectorstore.BM25_db import bm25_store
from app.vectorstore.index_registry import (
    VERSIONS_ROOT,
    compute_corpus_fingerprint,
    read_active_pointer,
    write_active_pointer,
    write_version_manifest,
    validate_version_artifacts,
)

#把当前进程内存里的FAISS索引和metadata存成一个带版本号的新目录；校验刚写下来的文件，
# 最后把活动指针更新到这个新版本
def prepare_current_index_version()->str:
    #FAISS索引对应的chunk信息列表
    metadata=[dict(item) for item in vector_store.metadata]

    #检查FAISS和metadata数量
    if vector_store.index.ntotal != len(metadata):
        raise RuntimeError(
            f"FAISS与metadata数量不一致"
            f"{vector_store.index.ntotal}!={len(metadata)}"
        )

    #让BM25使用同一批metadata
    if metadata:
        bm25_store.build(metadata)
    else:
        bm25_store.metadata=[]
        bm25_store.tokenized_corpus=[]
        bm25_store.bm25=None#没有可查询的BM25索引对象

    #生成版本号：类似20261207_094450_828355 ps:加入微妙降低同一秒生成两个相同版本号的概率
    version_id = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")

    #把版本号拼进版本根目录，创建这个目录
    version_dir=VERSIONS_ROOT/version_id
    version_dir.mkdir(parents=True,exist_ok=False)

    #把当前FAISS和metadata写进版本目录
    index_base=version_dir/"index"
    vector_store.save(str(index_base))

    #识别当前是不是IVF
    ivf_index=faiss.try_extract_index_ivf(vector_store.index)

    #组装manifest
    manifest = {
        "schema_version": 1,
        "version_id": version_id,
        "index_type": "ivf" if ivf_index is not None else "flat",
        "index_base": "index",
        "vector_count": vector_store.index.ntotal,
        "metadata_count": len(metadata),
        "chunk_count": len(metadata),
        "corpus_fingerprint": compute_corpus_fingerprint(metadata),
        "embedding_model": (
            "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
        ),
        "built_at": datetime.now(timezone.utc).isoformat(),
    }

    #只有当前索引确实是IVF才会记录这两个参数
    if ivf_index is not None:
        manifest["nlist"]=int(ivf_index.nlist)
        manifest["nprobe"]=int(ivf_index.nprobe)

    #写manifest，再从磁盘验证
    write_version_manifest(version_id,manifest)
    validate_version_artifacts(version_id)

    return version_id

def activate_index_version(version_id:str)->None:
    validate_version_artifacts(version_id)
    current_pointer=read_active_pointer()
    previous_version=(
        current_pointer["active_version"]
        if current_pointer is not None
        else None
    )

    write_active_pointer(
        active_version=version_id,
        previous_version=previous_version
    )

#把活动指针切回上一版，并让当前运行中的FAISS和BM24也加载那一版
#处理的是已经发布的新版本出问题，不撤销刚才的数据库上传
def rollback_active_index()->str:
    pointer=read_active_pointer()

    if pointer is None:
        raise RuntimeError("当前没有活动索引版本，无法回滚")

    current_version=pointer["active_version"]
    previous_version=pointer.get("previous_version")

    if not previous_version:
        raise RuntimeError("没有可回滚的上一版索引")

    #切指针之前先检查上一版是否完整
    validate_version_artifacts(previous_version)

    write_active_pointer(active_version=previous_version,previous_version=current_version)

    #指针写好后调用恢复函数。会重新读取活动指针，因此这次会加载刚切回的版本并重建BM25
    try:
        restore_active_index()
    #加载失败时恢复原指针和原索引，再把错误抛出去
    except Exception:
        write_active_pointer(
            active_version=current_version,
            previous_version=previous_version
        )
        restore_active_index()
        raise

    return previous_version


#补数据库提交失败后的内存恢复
def restore_active_index()->None:
    pointer=read_active_pointer()

    #没指针就用旧配置索引路径
    if pointer is None:
        index_base=settings.settings.faiss_index_base
    #有指针就取出版本号，校验该版本FAISS、metadata、manifest；根据manifest找到文件基名
    else:
        version_id=pointer["active_version"]
        manifest=validate_version_artifacts(version_id)
        index_base=VERSIONS_ROOT / version_id / manifest["index_base"]

    #从磁盘重新加载FAISS和metadata覆盖当前的vector_store对象里的索引与metadata
    vector_store.load(str(index_base))

    #如果metadata非空，就用恢复后的metadata重建bm25
    if vector_store.metadata:
        bm25_store.build(vector_store.metadata)
    else:
        bm25_store.metadata=[]
        bm25_store.tokenized_corpus=[]
        bm25_store.bm25=None


