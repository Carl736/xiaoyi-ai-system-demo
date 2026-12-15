from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from textwrap import dedent
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 评测只使用本机已下载的模型，避免运行时请求 Hugging Face。
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

from app.config import settings
from app.vectorstore.BM25_db import bm25_store, rrf_fuse
from app.vectorstore.index_registry import (
    VERSIONS_ROOT,
    read_active_pointer,
    validate_version_artifacts,
)
from app.vectorstore.reranker import rerank_candidates
from scripts.eval.eval_sweep import (
    load_local_embedding_function,
    load_project_index,
    read_jsonl,
    resolve_corpus,
)


DEFAULT_DATASET = (
    PROJECT_ROOT / "scripts" / "eval_data" / "multidiscipline_v2_60_gold_resolved.jsonl"
)
DEFAULT_REPORT = (
    PROJECT_ROOT / "scripts" / "eval_data" / "multidiscipline_v2_60_reranker_tune_result.md"
)
DEFAULT_DETAIL = (
    PROJECT_ROOT / "scripts" / "eval_data" / "multidiscipline_v2_60_reranker_tune_detail.json"
)


def get_active_index_base() -> Path:
    """优先使用活动指针指定的索引；没有指针时回退到旧配置。"""
    pointer = read_active_pointer()

    if pointer is not None:
        version_id = pointer["active_version"]
        manifest = validate_version_artifacts(version_id)
        return VERSIONS_ROOT / version_id / manifest["index_base"]

    configured_path = Path(settings.settings.faiss_index_base)
    if configured_path.is_absolute():
        return configured_path
    return PROJECT_ROOT / configured_path


def recall_at(ranked_ids: list[int], gold_ids: list[int], k: int) -> float:
    """单题 Recall@K = 前 K 名命中的 gold 数 / gold 总数。"""
    gold_set = set(gold_ids)
    if not gold_set:
        raise ValueError("gold 为空，不能计算 Recall")

    hit_count = len(set(ranked_ids[:k]) & gold_set)
    return hit_count / len(gold_set)


async def run_evaluation(args: argparse.Namespace) -> None:
    started = time.perf_counter()

    index_base = args.index_base or get_active_index_base()
    vector_store, metadata = load_project_index(index_base)

    document_id, user_id, corpus = resolve_corpus(
        metadata,
        args.document_id,
        args.user_id,
    )

    dataset_rows = read_jsonl(args.dataset)
    questions = [
        row
        for row in dataset_rows
        if row.get("layer") == "retrieval"
        and row.get("split") == args.split
        and row.get("gold")
    ]

    if not questions:
        raise RuntimeError(f"金标文件中没有可计分的 {args.split} 检索题")

    # BM25 使用当前加载索引中的 metadata 构建。
    bm25_store.build(metadata)

    # Embedding 使用本机缓存模型，不调用大模型 API。
    get_embedding = load_local_embedding_function()
    detail_rows: list[dict[str, Any]] = []

    for number, row in enumerate(questions, start=1):
        question = str(row["q"])
        gold_ids = [int(value) for value in row["gold"]]
        query_vector = get_embedding(question)

        vector_results = vector_store.search(
            query_vector=query_vector,
            top_k=args.candidate_k,
            user_id=user_id,
            document_ids=[document_id],
            threshold=args.threshold,
        )

        bm25_results = bm25_store.search(
            question=question,
            user_id=user_id,
            document_ids=[document_id],
            top_k=args.candidate_k,
        )

        # RRF 最多保留 candidate_k 个融合候选。
        candidates = rrf_fuse(
            vector_results=vector_results,
            bm25_results=bm25_results,
            top_k=args.candidate_k,
        )

        candidate_ids = [
            int(item["chunk_id"])
            for item in candidates
            if item.get("chunk_id") is not None
        ]

        # 对照组：不重排，直接取 RRF 排名前 top_k。
        rrf_top_ids = candidate_ids[:args.top_k]

        # 实验组：同一批 RRF 候选交给 CrossEncoder，再取 top_k。
        reranked = await rerank_candidates(
            question=question,
            candidates=candidates,
            top_k=args.top_k,
        )

        # reranker.py 出错时会回退 RRF 排名；防止把兜底结果误当成重排结果。
        if candidates and not all(
            "rerank_score" in item for item in reranked
        ):
            raise RuntimeError(
                "CrossEncoder 没有返回 rerank_score；"
                "本次评测中止，不能把 RRF 兜底结果当成重排结果。"
            )

        reranked_ids = [
            int(item["chunk_id"])
            for item in reranked
            if item.get("chunk_id") is not None
        ]

        detail_rows.append({
            "number": number,
            "q": question,
            "gold": gold_ids,
            "candidate_ids": candidate_ids,
            "rrf_top_ids": rrf_top_ids,
            "reranked_top_ids": reranked_ids,
            "candidate_recall_at_k": recall_at(
                candidate_ids,
                gold_ids,
                args.candidate_k,
            ),
            "rrf_recall_at_top_k": recall_at(
                rrf_top_ids,
                gold_ids,
                args.top_k,
            ),
            "reranker_recall_at_top_k": recall_at(
                reranked_ids,
                gold_ids,
                args.top_k,
            ),
            "rerank_scores": [
                {
                    "chunk_id": item.get("chunk_id"),
                    "score": item.get("rerank_score"),
                }
                for item in reranked
            ],
        })

        current = detail_rows[-1]
        print(
            f"[{number}/{len(questions)}] "
            f"RRF@{args.top_k}={current['rrf_recall_at_top_k']:.3f} "
            f"Reranker@{args.top_k}="
            f"{current['reranker_recall_at_top_k']:.3f}"
        )

    # 所有题跑完后，再统一计算平均 Recall 并写报告。
    count = len(detail_rows)
    candidate_recall = sum(
        row["candidate_recall_at_k"] for row in detail_rows
    ) / count
    rrf_recall = sum(
        row["rrf_recall_at_top_k"] for row in detail_rows
    ) / count
    reranker_recall = sum(
        row["reranker_recall_at_top_k"] for row in detail_rows
    ) / count

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.detail.parent.mkdir(parents=True, exist_ok=True)
    args.detail.write_text(
        json.dumps(detail_rows, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    elapsed = time.perf_counter() - started
    report = dedent(f"""\
        # Reranker 离线对照结果

        - 索引：`{index_base}`
        - document_id：`{document_id}`
        - user_id：`{user_id}`
        - 教材 chunk 数：{len(corpus)}
        - 数据集 split：`{args.split}`
        - 题数：{count}
        - 向量阈值：{args.threshold}
        - 每路候选数：{args.candidate_k}
        - RRF 融合候选上限：{args.candidate_k}
        - 最终返回数：{args.top_k}
        - 重排模型：`BAAI/bge-reranker-v2-m3`
        - 执行耗时：{elapsed:.2f} 秒

        | 指标 | Recall |
        |---|---:|
        | RRF 候选池 Recall@{args.candidate_k} | {candidate_recall:.4f} |
        | 不重排：RRF 直接取前 {args.top_k} 条 | {rrf_recall:.4f} |
        | 重排：CrossEncoder 取前 {args.top_k} 条 | {reranker_recall:.4f} |

        逐题排名和命中情况见 [{args.detail.name}]({args.detail.name})。
        """)

    args.report.write_text(report, encoding="utf-8")
    print(report)
    print(f"报告：{args.report}")
    print(f"明细：{args.detail}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="比较 RRF 排名与 CrossEncoder 重排的离线 Recall"
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--index-base", type=Path, default=None)
    parser.add_argument("--document-id", default=None)
    parser.add_argument("--user-id", type=int, default=None)
    parser.add_argument("--split", choices=["tune", "holdout"], default="tune")
    parser.add_argument("--candidate-k", type=int, default=30)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--threshold", type=float, default=0.25)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--detail", type=Path, default=DEFAULT_DETAIL)
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(run_evaluation(parse_args()))
