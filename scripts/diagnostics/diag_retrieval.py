"""检索链路诊断：自底向上逐层验证"""
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.vectorstore.faiss_db import vector_store
from app.utils.embedding import get_embedding
from app.config import settings
from app.vectorstore.index_registry import (
    VERSIONS_ROOT,
    read_active_pointer,
    validate_version_artifacts,
)

print("=== 1. 加载索引 ===")
pointer = read_active_pointer()
if pointer is not None:
    version_id = pointer["active_version"]
    manifest = validate_version_artifacts(version_id)
    index_base = VERSIONS_ROOT / version_id / manifest["index_base"]
else:
    index_base = Path(settings.settings.faiss_index_base)
    if not index_base.is_absolute():
        index_base = PROJECT_ROOT / index_base
vector_store.load(str(index_base))
print("ntotal:", vector_store.index.ntotal)
print("metadata 条数:", len(vector_store.metadata))
if vector_store.metadata:
    m0 = vector_store.metadata[0]
    print("keys:", list(m0.keys()))
    print("user_id:", m0.get("user_id"), "| chunk_id:", m0.get("chunk_id"))
    print("text前60字:", m0.get("text", "")[:60])
from collections import Counter
print(
    "user_id 分布：",
    Counter(
        item.get("user_id")
        for item in vector_store.metadata
    )
)
print("=== 2. 无阈值检索（看原始相似度）===")
document_id = "bfc02f25-c1ec-4a0f-86cf-6aeb9ce331e2"
q = get_embedding("温室效应的形成机制是什么？")
res = vector_store.search(
    query_vector=q,
    top_k=3,
    user_id=8,
    document_ids=[document_id],
    threshold=None,
)
print("命中数:", len(res))
for r in res:
    print(f"  score={r['score']:.4f} | user_id={r.get('user_id')} | {r['text'][:40]}")

print("=== 3. 阈值0.25检索 ===")
res2 = vector_store.search(
    query_vector=q,
    top_k=3,
    user_id=8,
    document_ids=[document_id],
    threshold=0.25,
)
print("命中数:", len(res2))
