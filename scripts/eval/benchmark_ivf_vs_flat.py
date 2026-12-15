"""在相同语料上比较 IVF 与精确 Flat 的 top-k 重合率和搜索延迟。"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import faiss
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 只用本地模型缓存，不请求 Hugging Face。
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from app.utils.embedding import get_embedding
from app.vectorstore.faiss_db import FAISSVectorStore
from app.config import settings
from app.vectorstore.index_registry import (
    VERSIONS_ROOT,
    read_active_pointer,
    validate_version_artifacts,
)


EVAL_DATA_DIR = PROJECT_ROOT / "scripts" / "eval_data"
DEFAULT_DATASET = EVAL_DATA_DIR / "multidiscipline_v2_60_input.jsonl"
DEFAULT_NPROBE_VALUES = [32]

TOP_K = 10
WARMUP_RUNS = 3
TIMED_RUNS = 20


def load_store(path: Path) -> FAISSVectorStore:
    store = FAISSVectorStore()
    store.load(str(path))
    return store


def get_ids(index, query_vector, k: int) -> set[int]:
    _, ids = index.search(query_vector, k)
    return {int(value) for value in ids[0] if value >= 0}


def get_active_index_base() -> Path:
    """优先使用活动版本；没有活动指针时回退到配置中的索引路径。"""
    pointer = read_active_pointer()
    if pointer is not None:
        version_id = pointer["active_version"]
        manifest = validate_version_artifacts(version_id)
        return VERSIONS_ROOT / version_id / manifest["index_base"]

    configured_path = Path(settings.settings.faiss_index_base)
    if configured_path.is_absolute():
        return configured_path
    return PROJECT_ROOT / configured_path


def build_flat_reference(ivf: FAISSVectorStore):
    """从 IVF 内保存的原始向量重建同语料的精确 Flat 索引。"""
    ivf_index = faiss.try_extract_index_ivf(ivf.index)
    if ivf_index is None:
        raise RuntimeError("活动索引不是 IVF；无法从中重建 Flat 对照索引")

    id_map = faiss.vector_to_array(faiss.downcast_index(ivf.index).id_map).astype(np.int64)
    if len(id_map) != ivf.index.ntotal or len(set(map(int, id_map))) != len(id_map):
        raise RuntimeError("IVF 索引中的 chunk ID 映射缺失或重复")
    metadata_ids = [int(item["chunk_id"]) for item in ivf.metadata]
    if set(map(int, id_map)) != set(metadata_ids):
        raise RuntimeError("IVF 中的 chunk ID 与 metadata 不一致")

    inner_index = faiss.downcast_index(faiss.downcast_index(ivf.index).index)
    inner_index.make_direct_map()
    vectors = np.empty((len(id_map), ivf.dimension), dtype=np.float32)
    for internal_id in range(len(id_map)):
        vectors[internal_id] = inner_index.reconstruct(internal_id)

    if ivf_index.metric_type == faiss.METRIC_INNER_PRODUCT:
        flat_base = faiss.IndexFlatIP(ivf.dimension)
    elif ivf_index.metric_type == faiss.METRIC_L2:
        flat_base = faiss.IndexFlatL2(ivf.dimension)
    else:
        raise RuntimeError(f"不支持的 IVF 距离类型：{ivf_index.metric_type}")

    flat_index = faiss.IndexIDMap(flat_base)
    flat_index.add_with_ids(vectors, id_map)
    return flat_index, ivf_index


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="用当前多学科 v2 题集比较活动 IVF 与同语料 Flat 索引。"
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--index-base", type=Path, default=None,
                        help="IVF 索引基路径；默认读取活动索引版本")
    parser.add_argument("--split", choices=["tune", "holdout"], default="holdout")
    parser.add_argument("--top-k", type=int, default=TOP_K)
    parser.add_argument("--nprobe-values", type=int, nargs="+",
                        default=DEFAULT_NPROBE_VALUES)
    parser.add_argument("--warmup-runs", type=int, default=WARMUP_RUNS)
    parser.add_argument("--timed-runs", type=int, default=TIMED_RUNS)
    return parser.parse_args()


def main():
    args = parse_args()
    index_base = args.index_base or get_active_index_base()
    ivf = load_store(index_base)

    flat_index, ivf_index = build_flat_reference(ivf)

    rows = [
        json.loads(line)
        for line in args.dataset.read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    questions = [
        row["q"]
        for row in rows
        if row.get("layer") == "retrieval"
        and row.get("split") == args.split
    ]

    if not questions:
        raise RuntimeError(f"数据集中没有 split={args.split!r} 的 retrieval 题")

    # 每道题只生成一次向量，Flat 和 IVF 使用同一条查询向量。
    query_vectors = []
    for question in questions:
        vector = get_embedding(question)
        query_vectors.append(ivf._prepare_vectors(vector))

    print(f"活动 IVF 索引：{index_base}")
    print(f"评测数据：{args.dataset}")
    print(f"split：{args.split}")
    print(f"问题数：{len(query_vectors)}")
    print(f"索引向量数：{ivf.index.ntotal}")
    print(f"IVF nlist：{ivf_index.nlist}")
    print(f"测试 TOP_K：{args.top_k}")
    print(f"每个设置重复计时：{args.timed_runs} 次")
    print("Flat 对照：由同一 IVF 版本中的原始向量在内存中重建")
    print()

    for nprobe in args.nprobe_values:
        ivf_index.nprobe = nprobe

        overlaps = []
        flat_times_ms = []
        ivf_times_ms = []

        for query_vector in query_vectors:
            # Flat 的 top-10 是本题的精确近邻参考名单。
            flat_ids = get_ids(flat_index, query_vector, args.top_k)

            # 预热搜索，不计入延迟，避免首次调用影响测量。
            for _ in range(args.warmup_runs):
                get_ids(flat_index, query_vector, args.top_k)
                get_ids(ivf.index, query_vector, args.top_k)

            # 交替测 Flat 和 IVF，只计 FAISS search 调用时间。
            for _ in range(args.timed_runs):
                started = time.perf_counter_ns()
                get_ids(flat_index, query_vector, args.top_k)
                flat_times_ms.append((time.perf_counter_ns() - started) / 1_000_000)

                started = time.perf_counter_ns()
                ivf_ids = get_ids(ivf.index, query_vector, args.top_k)
                ivf_times_ms.append((time.perf_counter_ns() - started) / 1_000_000)

            overlaps.append(len(flat_ids & ivf_ids) / len(flat_ids))

        print(
            f"nprobe={nprobe:>3} | "
            f"近似召回@{args.top_k}={np.mean(overlaps):.4f} | "
            f"Flat p50/p95={np.percentile(flat_times_ms, 50):.3f}/"
            f"{np.percentile(flat_times_ms, 95):.3f} ms | "
            f"IVF p50/p95={np.percentile(ivf_times_ms, 50):.3f}/"
            f"{np.percentile(ivf_times_ms, 95):.3f} ms"
        )


if __name__ == "__main__":
    main()
