"""Offline retrieval-parameter sweep for the multidisciplinary v2 evaluation set.

Run from the repository root:
    python -m scripts.eval.eval_sweep --map-only
    python -m scripts.eval.eval_sweep

This script uses the local FAISS metadata/index and local embedding model. It
never calls an LLM API and never enters the Agent or degradation-retry loop.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
#定义默认路径和目标教材
EVAL_DATA_DIR = PROJECT_ROOT / "scripts" / "eval_data"
DEFAULT_DATASET = EVAL_DATA_DIR / "multidiscipline_v2_60_input.jsonl"
DEFAULT_RESOLVED = EVAL_DATA_DIR / "multidiscipline_v2_60_gold_resolved.jsonl"
DEFAULT_REPORT = EVAL_DATA_DIR / "multidiscipline_v2_60_sweep_result.md"
DEFAULT_DETAIL = EVAL_DATA_DIR / "multidiscipline_v2_60_sweep_detail.json"
TARGET_SOURCE_NAME = "多学科真实文本语料-v2-完整版.pdf"

#把终端输出设为UTF8.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

#建立参数解析器：可以用默认值运行也可以在命令行覆盖参数
def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="离线扫描教材检索参数，不调用大模型 API。")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET, help="输入 JSONL 金标文件")
    parser.add_argument("--index-base", type=Path, default=None, help="FAISS 索引基路径，不带 .faiss/.pkl；默认使用活动版本")
    parser.add_argument("--resolved", type=Path, default=DEFAULT_RESOLVED, help="重映射后的 JSONL 文件")
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT, help="Markdown 汇总报告")
    parser.add_argument("--detail", type=Path, default=DEFAULT_DETAIL, help="逐题 JSON 明细")
    parser.add_argument("--document-id", help="目标教材 document_id；默认从 FAISS metadata 按教材文件名唯一识别")
    parser.add_argument("--user-id", type=int, help="教材所属用户；默认从 FAISS metadata 读取并校验")
    parser.add_argument("--map-only", action="store_true", help="只映射 anchor 并输出人工核对表，不运行扫参")
    parser.add_argument("--split", choices=["tune"], default="tune", help="扫参只允许 tune，holdout 留到后续阶段")
    parser.add_argument("--baseline-threshold", type=float, default=0.25)
    parser.add_argument("--baseline-top-k", type=int, default=3)
    parser.add_argument("--baseline-pool-mult", type=int, default=1)
    parser.add_argument("--pool-mults", type=int, nargs="+", default=[1, 4])
    parser.add_argument("--thresholds", type=float, nargs="+", default=[0.15, 0.20, 0.25, 0.30, 0.35])
    parser.add_argument("--top-k-values", type=int, nargs="+", default=[3, 5, 8])
    return parser.parse_args()


#按行读取JSONL，每一行变成一个字典也就是一道题的题目
def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise FileNotFoundError(f"找不到金标 JSONL：{path}")
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"JSONL 第 {line_number} 行不是合法 JSON：{exc}") from exc
            row["_line_number"] = line_number
            rows.append(row)
    return rows

#读取本机教材分块
def load_project_index(index_base: Path) -> tuple[Any, list[dict[str, Any]]]:
    # Delay project imports until the path has been prepared. Loading this
    # module reads local index files only; no database or model API is used.
    from app.vectorstore.faiss_db import FAISSVectorStore

    store = FAISSVectorStore()
    store.load(str(index_base))
    if store.index.ntotal != len(store.metadata):
        raise RuntimeError(
            f"FAISS 向量数与 metadata 条数不一致：{store.index.ntotal} != {len(store.metadata)}"
        )
    return store, store.metadata


def get_active_index_base() -> Path:
    """优先使用活动版本；首次迁移时回退到配置中的索引路径。"""
    from app.config import settings
    from app.vectorstore.index_registry import (
        VERSIONS_ROOT,
        read_active_pointer,
        validate_version_artifacts,
    )

    pointer = read_active_pointer()
    if pointer is not None:
        version_id = pointer["active_version"]
        manifest = validate_version_artifacts(version_id)
        return VERSIONS_ROOT / version_id / manifest["index_base"]

    configured_path = Path(settings.settings.faiss_index_base)
    if configured_path.is_absolute():
        return configured_path
    return PROJECT_ROOT / configured_path

#删掉文本里的所有空白字符
def normalized_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


#删掉空白字符
def anchor_match_text(value: str) -> str:
    # PDF extraction may insert line breaks in the middle of a phrase. Treat
    # all whitespace as formatting so an otherwise exact anchor still maps.
    return re.sub(r"\s+", "", value)


#从metadate里定位所属用户和目标教材，并按块顺序整理好这本教材的chunk
def resolve_corpus(
    metadata: list[dict[str, Any]],
    document_id_override: str | None,
    user_id_override: int | None,
) -> tuple[str, int, list[dict[str, Any]]]:
    if document_id_override:
        candidates = [item for item in metadata if str(item.get("document_id")) == document_id_override]
    else:
        candidates = [
            item for item in metadata
            if Path(str(item.get("source", "")).replace("\\", "/")).name == TARGET_SOURCE_NAME
        ]
    if not candidates:
        raise RuntimeError(
            f"FAISS metadata 中找不到目标教材 {TARGET_SOURCE_NAME!r}；"
            "请确认 --index-base 或显式传入 --document-id。"
        )

    corpus_ids = {str(item.get("document_id")) for item in candidates}
    if len(corpus_ids) != 1:
        raise RuntimeError(
            f"目标教材在索引中对应多个 document_id：{sorted(corpus_ids)}；请用 --document-id 明确指定。"
        )
    document_id = next(iter(corpus_ids))
    corpus = [item for item in candidates if str(item.get("document_id")) == document_id]
    owners = {int(item["user_id"]) for item in corpus if item.get("user_id") is not None}
    if len(owners) != 1:
        raise RuntimeError(f"目标教材 metadata 的 user_id 不唯一或缺失：{sorted(owners)}")
    corpus_user_id = next(iter(owners))
    if user_id_override is not None and user_id_override != corpus_user_id:
        raise RuntimeError(f"--user-id={user_id_override} 与教材 metadata 所属用户 {corpus_user_id} 不一致")

    # FAISS metadata is appended in ingestion order. Prefer explicit chunk_index
    # when available; otherwise chunk_id is the stable database ordering key.
    corpus.sort(key=lambda item: (item.get("chunk_index", item.get("chunk_id", 0)), item.get("chunk_id", 0)))
    return document_id, corpus_user_id, corpus


def md_cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def preview(value: str, size: int = 40) -> str:
    return normalized_whitespace(value)[:size]

#怎样改写gold
def map_anchors(
    dataset_rows: list[dict[str, Any]],
    corpus: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str, list[int]]:
    by_question: list[dict[str, Any]] = []
    output_rows: list[str] = []
    output_rows.append("| 题号 | 问题 | anchor 命中的本库 chunk_id | 页码 | 命中块开头 40 字 | 下一块开头 40 字 |")
    output_rows.append("|---:|---|---|---:|---|---|")
    misses: list[int] = []
    retrieval_rows = [row for row in dataset_rows if row.get("layer") == "retrieval"]#只处理layer等于retrieval的题，防幻觉的题没有要检索的gold chunk，不参与这部分
    #逐题编号方便输出第几题没找到
    for index, row in enumerate(retrieval_rows, start=1):
        anchor = row.get("anchor")
        #检查anchor是否缺失或不是有效字符串，没有anchor就记miss，打印错误并跳过，不用旧gold顶替
        if not isinstance(anchor, str) or not anchor.strip():
            print(f"\n!!! ANCHOR ERROR: 第 {index} 题缺少有效 anchor，跳过该题。", file=sys.stderr)
            misses.append(index)
            output_rows.append(f"| {index} | {md_cell(row.get('q', ''))} | **未找到：anchor 缺失** | — | — | — |")
            continue
        #如果没有任何chunk包含anchor，就报错跳过题目
        normalized_anchor = anchor_match_text(anchor)
        matches = [item for item in corpus if normalized_anchor in anchor_match_text(str(item.get("text", "")))]
        if not matches:
            print(
                f"\n!!! ANCHOR NOT FOUND: 第 {index} 题；未使用原 gold id，已跳过。问题：{row.get('q', '')}",
                file=sys.stderr,
            )
            misses.append(index)
            output_rows.append(f"| {index} | {md_cell(row.get('q', ''))} | **未找到；该题不进入 resolved 集** | — | — | — |")
            continue

        resolved_ids = list(dict.fromkeys(int(item["chunk_id"]) for item in matches))
        row_copy = {key: value for key, value in row.items() if key != "_line_number"}
        row_copy["gold"] = resolved_ids
        by_question.append(row_copy)

        positions = {int(item["chunk_id"]): pos for pos, item in enumerate(corpus)}
        for match in matches:
            chunk_id = int(match["chunk_id"])
            pos = positions[chunk_id]
            next_item = corpus[pos + 1] if pos + 1 < len(corpus) else None
            next_text = preview(str(next_item.get("text", ""))) if next_item else "（无下一块）"
            output_rows.append(
                "| {n} | {q} | {cid} | {page} | {text} | {next_text} |".format(
                    n=index,
                    q=md_cell(row.get("q", "")),
                    cid=chunk_id,
                    page=match.get("page", "—"),
                    text=md_cell(preview(str(match.get("text", "")))),
                    next_text=md_cell(next_text),
                )
            )

    return by_question, "\n".join(output_rows), misses


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def load_local_embedding_function():
    # Force the sentence-transformer loader to use its local cache only.
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from app.utils.embedding import get_embedding
    return get_embedding


def retrieve_ranked_ids(
    question: str,
    *,
    vector_store: Any,
    bm25_store: Any,
    get_embedding: Any,
    user_id: int,
    document_id: str,
    threshold: float,
    top_k: int,
    pool_mult: int,
    legs: str = "hybrid",
) -> list[int]:
    """Run selected retrieval legs, preserving their full ranking for evaluation."""
    if legs not in {"vector", "bm25", "hybrid"}:
        raise ValueError("legs 必须是 'vector'、'bm25' 或 'hybrid'")
    candidate_count = top_k * pool_mult
    vector_results = []
    bm25_results = []
    if legs in {"vector", "hybrid"}:
        query_vector = get_embedding(question)
        # `threshold_override` belongs to the Agent wrapper; this direct adapter
        # passes its value to the low-level FAISS `threshold` argument instead.
        vector_results = vector_store.search(
            query_vector=query_vector,
            top_k=candidate_count,
            user_id=user_id,
            document_ids=[document_id],
            threshold=threshold,
        )
    if legs in {"bm25", "hybrid"}:
        bm25_results = bm25_store.search(
            question=question,
            user_id=user_id,
            document_ids=[document_id],
            top_k=candidate_count,
        )
    if legs == "vector":
        ranked = vector_results
    elif legs == "bm25":
        ranked = bm25_results
    else:
        from app.vectorstore.BM25_db import rrf_fuse
        ranked = rrf_fuse(
            vector_results=vector_results,
            bm25_results=bm25_results,
            # Keep the complete union of both candidate lists. The sweep needs
            # ranks beyond the configured return top_k to calculate Recall@6.
            top_k=len(vector_results) + len(bm25_results),
        )
    return [int(item["chunk_id"]) for item in ranked if item.get("chunk_id") is not None]


def recall_at(ranked_ids: list[int], gold_ids: list[int], k: int) -> tuple[float, int]:
    if not gold_ids:
        raise ValueError("Recall 不能对空 gold 集计算")
    hit_count = len(set(ranked_ids[:k]) & set(gold_ids))
    return hit_count / len(set(gold_ids)), hit_count


def score_config(
    questions: list[dict[str, Any]],
    *,
    vector_store: Any,
    bm25_store: Any,
    get_embedding: Any,
    user_id: int,
    document_id: str,
    threshold: float,
    top_k: int,
    pool_mult: int,
    legs: str = "hybrid",
) -> tuple[dict[str, float], list[dict[str, Any]]]:
    per_question: list[dict[str, Any]] = []
    recalls3: list[float] = []
    recalls6: list[float] = []
    recalls_at_k: list[float] = []
    returned_chunk_counts: list[int] = []
    for row in questions:
        gold_ids = [int(value) for value in row.get("gold", [])]
        if not gold_ids:
            continue
        ranked = retrieve_ranked_ids(
            str(row["q"]), vector_store=vector_store, bm25_store=bm25_store,
            get_embedding=get_embedding, user_id=user_id, document_id=document_id,
            threshold=threshold, top_k=top_k, pool_mult=pool_mult, legs=legs,
        )
        recall3, hits3 = recall_at(ranked, gold_ids, 3)
        recall6, hits6 = recall_at(ranked, gold_ids, 6)
        recall_k, hits_k = recall_at(ranked, gold_ids, top_k)
        returned_chunk_count = min(top_k, len(ranked))
        recalls3.append(recall3)
        recalls6.append(recall6)
        recalls_at_k.append(recall_k)
        returned_chunk_counts.append(returned_chunk_count)
        per_question.append({
            "q": row["q"],
            "intent": row.get("intent", "未标注"),
            "gold": gold_ids,
            "ranked_chunk_ids": ranked,
            "recall_at_3": recall3,
            "recall_at_6": recall6,
            "recall_at_k": recall_k,
            "hits_at_3": hits3,
            "hits_at_6": hits6,
            "hits_at_k": hits_k,
            "returned_chunk_count": returned_chunk_count,
        })
    if not recalls3:
        raise RuntimeError("当前 split 没有可计分题目；检查映射结果和 split。")
    return {
        "recall_at_3": sum(recalls3) / len(recalls3),
        "recall_at_6": sum(recalls6) / len(recalls6),
        "recall_at_k": sum(recalls_at_k) / len(recalls_at_k),
        "avg_returned_chunk_count": sum(returned_chunk_counts) / len(returned_chunk_counts),
        "question_count": float(len(recalls3)),
    }, per_question


def config_label(config: dict[str, Any]) -> str:
    return "阈值={threshold:g}, top_k={top_k}, pool_mult={pool_mult}".format(**config)


def pick_winner(rows: list[dict[str, Any]], tie_breaker: str) -> dict[str, Any]:
    def key(row: dict[str, Any]) -> tuple[float, float, float, float]:
        config = row["config"]
        final = -float(config[tie_breaker]) if tie_breaker != "threshold_distance" else -abs(float(config["threshold"]) - 0.25)
        return (row["metrics"]["recall_at_6"], row["metrics"]["recall_at_3"], final, -float(config["threshold"]))
    return max(rows, key=key)


def pick_top_k_winner(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Choose C by recall at each row's own return depth; prefer lower cost on ties."""
    return max(
        rows,
        key=lambda row: (
            row["metrics"]["recall_at_k"],
            -float(row["config"]["top_k"]),
        ),
    )


def metric_table(title: str, rows: list[dict[str, Any]], *, top_k_metric: bool = False) -> str:
    if top_k_metric:
        lines = [
            f"### {title}", "",
            "| 配置 | Recall@top_k（返回 top_k 个时的召回） | 平均实际返回 chunk 数 |",
            "|---|---:|---:|",
        ]
    else:
        lines = [f"### {title}", "", "| 配置 | Recall@3 | Recall@6 |", "|---|---:|---:|"]
    for row in rows:
        config = row["config"]
        metrics = row["metrics"]
        if top_k_metric:
            lines.append(
                f"| {md_cell(config_label(config))} | {metrics['recall_at_k']:.4f} | "
                f"{metrics['avg_returned_chunk_count']:.2f} |"
            )
        else:
            lines.append(
                f"| {md_cell(config_label(config))} | {metrics['recall_at_3']:.4f} | {metrics['recall_at_6']:.4f} |"
            )
    lines.append("")
    return "\n".join(lines)


def run_sweep(args: argparse.Namespace, vector_store: Any, corpus: list[dict[str, Any]], document_id: str, user_id: int) -> None:
    if not args.resolved.is_file():
        print("未找到 gold_resolved.jsonl，先自动执行 anchor 重映射。")
        dataset_rows = read_jsonl(args.dataset)
        resolved_rows, mapping_table, misses = map_anchors(dataset_rows, corpus)
        print(mapping_table)
        print(f"anchor 未找到：{len(misses)} 题。")
        write_jsonl(args.resolved, resolved_rows)
        print(f"已写入：{args.resolved}")

    source_rows = read_jsonl(args.dataset)
    resolved_rows = read_jsonl(args.resolved)
    questions = [row for row in resolved_rows if row.get("layer") == "retrieval" and row.get("split") == args.split and row.get("gold")]
    if not questions:
        raise RuntimeError(f"{args.resolved} 中没有 split={args.split!r} 的可计分 retrieval 题。")
    resolved_questions = {row.get("q") for row in resolved_rows}
    missing_source_rows = [
        row for row in source_rows
        if row.get("layer") == "retrieval" and row.get("split") == args.split and row.get("q") not in resolved_questions
    ]
    if missing_source_rows:
        print(
            f"!!! {len(missing_source_rows)} 道 {args.split} 题的 anchor 未映射成功；"
            "按要求跳过这些题，不会使用原 gold id。",
            file=sys.stderr,
        )
    valid_ids = {int(item["chunk_id"]) for item in corpus}
    invalid_gold = [
        (row.get("q"), value)
        for row in questions
        for value in row.get("gold", [])
        if int(value) not in valid_ids
    ]
    if invalid_gold:
        raise ValueError(f"gold_resolved.jsonl 含不属于目标教材的 chunk_id：{invalid_gold}")

    from app.vectorstore.BM25_db import bm25_store
    bm25_store.build(vector_store.metadata)
    embed = load_local_embedding_function()
    configs: dict[str, list[dict[str, Any]]] = {}
    base = {"threshold": args.baseline_threshold, "top_k": args.baseline_top_k, "pool_mult": args.baseline_pool_mult}

    def evaluate(config: dict[str, Any], *, legs: str = "hybrid") -> dict[str, Any]:
        metrics, per_question = score_config(
            questions, vector_store=vector_store, bm25_store=bm25_store,
            get_embedding=embed, user_id=user_id, document_id=document_id,
            threshold=config["threshold"], top_k=config["top_k"], pool_mult=config["pool_mult"],
            legs=legs,
        )
        return {"config": {**config, "legs": legs}, "metrics": metrics, "per_question": per_question}

    configs["baseline"] = [evaluate(base)]
    configs["A_pool_depth"] = [
        evaluate({**base, "pool_mult": pool_mult}) for pool_mult in sorted(set(args.pool_mults))
    ]
    winner_a = pick_winner(configs["A_pool_depth"], "pool_mult")
    pool_winner = int(winner_a["config"]["pool_mult"])

    configs["B_threshold"] = [
        evaluate({"threshold": threshold, "top_k": args.baseline_top_k, "pool_mult": pool_winner})
        for threshold in sorted(set(args.thresholds))
    ]
    winner_b = pick_winner(configs["B_threshold"], "threshold_distance")
    threshold_winner = float(winner_b["config"]["threshold"])

    configs["C_top_k"] = [
        evaluate({"threshold": threshold_winner, "top_k": top_k, "pool_mult": pool_winner})
        for top_k in sorted(set(args.top_k_values))
    ]
    winner_c = pick_top_k_winner(configs["C_top_k"])

    # Ablation holds the baseline parameters fixed and changes only which
    # retrieval leg contributes a ranking. Reuse baseline's already-scored
    # hybrid result so the two fusion rows cannot drift apart.
    ablation_rows = [
        evaluate(base, legs="vector"),
        evaluate(base, legs="bm25"),
        configs["baseline"][0],
    ]
    ablation_rows[0]["label"] = "仅向量腿"
    ablation_rows[1]["label"] = "仅 BM25 腿"
    ablation_rows[2]["label"] = "双路 RRF 融合"

    elapsed_note = "离线本地执行；实际耗时见命令行末尾（耗时不写入文件，以保持同结果文件可重复生成）。"
    corpus_sources = sorted({
        Path(str(item.get("source", "")).replace("\\", "/")).name
        for item in corpus
        if item.get("source")
    })
    corpus_label = ", ".join(corpus_sources) if corpus_sources else f"document_id={document_id}"

    report_lines = [
        "# 检索层参数扫描结果", "",
        f"- 语料：`{corpus_label}`", f"- document_id：`{document_id}`",
        f"- 教材所属 user_id：`{user_id}`", f"- 本库 chunk 总数：{len(corpus)}",
        f"- split：`{args.split}`；计分题数：{len(questions)}",
        f"- anchor 未映射并跳过：{len(missing_source_rows)} 题",
        f"- 执行：{elapsed_note}",
        "- 检索链路：本地 Embedding → FAISS（阈值过滤）+ BM25 → 原项目 RRF（常数 60），不进入 Agent、降级或模型 API。",
        "- A/B 选择规则：先比较 Recall@6，再比较 Recall@3；并列时 A 取较小 pool_mult，B 取最接近基线 0.25 的阈值。",
        "- C 选择规则：比较各自返回 top_k 个结果时的 Recall@top_k；同值取较小 top_k。该指标对应实际返回给后续上下文的 chunk 数。",
        "",
        metric_table("基线", configs["baseline"]),
        metric_table("实验 A：候选池深度（只改变 pool_mult）", configs["A_pool_depth"]),
        f"A 胜者：`{config_label(winner_a['config'])}`。", "",
        metric_table("实验 B：向量相似度阈值（只改变 threshold）", configs["B_threshold"]),
        f"B 胜者：`{config_label(winner_b['config'])}`。", "",
        metric_table("实验 C：最终 top_k（只改变 top_k）", configs["C_top_k"], top_k_metric=True),
        f"C 胜者（当前离线最优候选）：`{config_label(winner_c['config'])}`；最多返回 "
        f"{winner_c['config']['top_k']} 个 chunk，平均实际返回 "
        f"{winner_c['metrics']['avg_returned_chunk_count']:.2f} 个（上下文代价）。", "",
        "## 每题明细", "",
        f"逐题完整排名及命中数见 [{args.detail.name}]({args.detail.name})。", "",
    ]
    for number, row in enumerate(questions, start=1):
        anchor = f"q-{number:02d}"
        report_lines.extend([
            f"### <a id=\"{anchor}\"></a>题 {number}：{row['q']}", "",
            f"- Gold：`{json.dumps(row['gold'], ensure_ascii=False)}`；明细文件：[JSON]({args.detail.name})",
        ])
        for experiment_name, experiment_rows in configs.items():
            result = next(item for item in experiment_rows if item["per_question"][number - 1]["q"] == row["q"])
            detail = result["per_question"][number - 1]
            if experiment_name == "C_top_k":
                report_lines.append(
                    f"- {experiment_name} / {config_label(result['config'])}：排名 `{detail['ranked_chunk_ids']}`；"
                    f"Recall@top_k 命中 {detail['hits_at_k']}，实际返回 {detail['returned_chunk_count']} 个 chunk。"
                )
            else:
                report_lines.append(
                    f"- {experiment_name} / {config_label(result['config'])}：排名 `{detail['ranked_chunk_ids']}`；"
                    f"Recall@3 命中 {detail['hits_at_3']}，Recall@6 命中 {detail['hits_at_6']}。"
                )
        report_lines.append("")

    report_lines.extend([
        "## 附实验：双路消融（基线参数固定）", "",
        "只切换参与排名的检索腿；单路按自身原始排名计分，融合按完整 RRF 排名计分。",
        "",
        "| 检索方式 | Recall@3 | Recall@6 |", "|---|---:|---:|",
    ])
    for result in ablation_rows:
        report_lines.append(
            f"| {result['label']} | {result['metrics']['recall_at_3']:.4f} | "
            f"{result['metrics']['recall_at_6']:.4f} |"
        )
    report_lines.extend(["", "## 基线与融合配置的意图分组 Recall", ""])
    grouped_configs = [
        ("基线（双路融合）", configs["baseline"][0]["per_question"]),
        ("消融：双路 RRF 融合", ablation_rows[2]["per_question"]),
    ]
    intent_order = ["专有名词", "意译改写", "两者兼有"]
    report_lines.extend([
        "| 配置 | 意图 | 题数 | Recall@3 | Recall@6 |",
        "|---|---|---:|---:|---:|",
    ])
    for config_name, details in grouped_configs:
        for intent in intent_order:
            group = [item for item in details if item["intent"] == intent]
            if not group:
                report_lines.append(f"| {config_name} | {intent} | 0 | — | — |")
                continue
            mean3 = sum(item["recall_at_3"] for item in group) / len(group)
            mean6 = sum(item["recall_at_6"] for item in group) / len(group)
            report_lines.append(
                f"| {config_name} | {intent} | {len(group)} | {mean3:.4f} | {mean6:.4f} |"
            )
    report_lines.append("")

    detail_data = {
        "corpus": {"document_id": document_id, "user_id": user_id, "chunk_count": len(corpus)},
        "split": args.split,
        "selection_rule": {
            "A_pool_depth_and_B_threshold": "Recall@6 优先、Recall@3 次之；并列时按各实验规则。",
            "C_top_k": "比较每个配置自己的 Recall@top_k；同值取较小 top_k。",
        },
        "experiments": {
            name: [
                {
                    "config": result["config"],
                    "metrics": result["metrics"],
                    "questions": result["per_question"],
                }
                for result in rows
            ]
            for name, rows in configs.items()
        },
        "ablation": [
            {
                "label": result["label"],
                "config": result["config"],
                "metrics": result["metrics"],
                "questions": result["per_question"],
            }
            for result in ablation_rows
        ],
        "winners": {"A_pool_depth": winner_a["config"], "B_threshold": winner_b["config"], "C_top_k": winner_c["config"]},
    }
    args.report.write_text("\n".join(report_lines).rstrip() + "\n", encoding="utf-8", newline="\n")
    args.detail.write_text(json.dumps(detail_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    print("\n".join(report_lines[:24]))
    print(f"\n报告：{args.report}")
    print(f"逐题明细：{args.detail}")


def main() -> None:
    args = parse_args()
    numeric_values = [args.baseline_top_k, args.baseline_pool_mult, *args.pool_mults, *args.top_k_values]
    if any(value <= 0 for value in numeric_values):
        raise ValueError("top_k 和 pool_mult 都必须是正整数。")
    if any(not 0 <= value <= 1 for value in [args.baseline_threshold, *args.thresholds]):
        raise ValueError("相似度阈值必须位于 [0, 1]。")
    started = time.perf_counter()
    dataset_rows = read_jsonl(args.dataset)#读取jionl文件，每一行读成一道题
    index_base = args.index_base or get_active_index_base()
    vector_store, metadata = load_project_index(index_base)#从本机文件加载FAISS向量和metadata
    #corpus就是这本教材的全部chunk，后续脚本在他里面映射金标，跑检索
    document_id, user_id, corpus = resolve_corpus(metadata, args.document_id, args.user_id)#确认本次评测用哪本教材
    print(f"目标语料 document_id={document_id}，user_id={user_id}，chunk 总数={len(corpus)}")

    if args.map_only:
        #是否只做映射
        resolved_rows, mapping_table, misses = map_anchors(dataset_rows, corpus)
        print(mapping_table)
        print(f"\nanchor 未找到：{len(misses)} 题；已跳过，不会回退使用原 gold id。")
        write_jsonl(args.resolved, resolved_rows)
        print(f"已写入重映射题集：{args.resolved}")
    else:
        run_sweep(args, vector_store, corpus, document_id, user_id)

    print(f"脚本耗时：{time.perf_counter() - started:.3f} 秒")


if __name__ == "__main__":
    main()
