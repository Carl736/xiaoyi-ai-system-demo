# 小易 AI 检索评测结果汇总

更新时间：2026-12-14。旧的 `ivf_60` 结果属于早期测试语料，已清理，不纳入当前结论。

## 当前语料与索引

- 教材：`多学科真实文本语料-v2-完整版.pdf`
- `document_id`：`bfc02f25-c1ec-4a0f-86cf-6aeb9ce331e2`
- 教材所属 `user_id`：8
- 教材 chunk 数：17,226
- 活动 IVF 索引：`20261214_060722_597303`，总计 34,288 个向量，`nlist=100`、`nprobe=32`
- 评测集：60 道检索题，tune 30 题、holdout 30 题；anchor 未映射题数为 0

## 1. IVF 与 Flat 性能对照

在同一个活动 IVF 版本上，从 IVF 保存的向量重建精确 Flat 基线；使用多学科 v2 的 holdout 题，`top_k=10`、`nprobe=32`，每题重复计时 20 次。

| 指标 | Flat | IVF |
|---|---:|---:|
| p50 搜索延迟 | 5.998 ms | 1.387 ms |
| p95 搜索延迟 | 7.156 ms | 2.590 ms |

- IVF 的近似 Recall@10（与 Flat top-10 的重合率）：**0.9700**，平均每题约 9.7 个结果与 Flat top-10 重合。
- 搜索延迟约提升：p50 **4.33 倍**，p95 **2.76 倍**。
- 该 Recall 衡量 IVF 近似搜索与精确 Flat 的邻居重合程度，**不是**金标语义召回率。
- 延迟只计 FAISS 搜索调用，不含 Embedding、BM25、RRF、Reranker 或 LLM。

命令行原始输出见用户 2026-12-14 的 holdout 基准运行记录；脚本为 [benchmark_ivf_vs_flat.py](eval/benchmark_ivf_vs_flat.py)。

## 2. 混合检索参数扫参

在当前活动 IVF 上，使用 tune 30 题；链路为 Embedding → FAISS + BM25 → RRF，未进入 Agent、降级重试或 LLM。

| 配置/实验 | Recall@3 | Recall@6 / Recall@top-k | 观察 |
|---|---:|---:|---|
| 基线：阈值 0.25、top_k 3、pool_mult 1 | 0.4333 | 0.5000 | 当前浅池基线 |
| pool_mult 4 | 0.4000 | 0.5000 | 加深候选池没有收益，@3 略降 |
| 阈值 0.15–0.35 | 均为 0.4333 | 均为 0.5000 | 这组 tune 题上排名不变 |
| top_k 3 | — | 0.4333 | 返回 3 块 |
| top_k 5 | — | 0.5000 | 返回 5 块 |
| top_k 8 | — | 0.5333 | 返回 8 块，召回提高但上下文增加 |

- 候选池胜者：`pool_mult=1`。
- 阈值胜者按规则取基线附近的 `0.25`；本次扫值对排序没有影响。
- top_k 实验按各自的 Recall@top_k 比较，`top_k=8` 得分最高；这只是 30 道 tune 题上的候选，不代表已确认线上最佳配置。

报告：[multidiscipline_v2_60_sweep_result.md](eval_data/multidiscipline_v2_60_sweep_result.md)；逐题明细：[multidiscipline_v2_60_sweep_detail.json](eval_data/multidiscipline_v2_60_sweep_detail.json)。

## 3. Reranker 离线对照

对比 RRF 候选池直接取前 3 个 chunk，与 BGE CrossEncoder 重排后取前 3 个。评测只统计金标 chunk Recall，不生成答案。

| Split | RRF 候选池 Recall@10 | RRF 直接取前 3 | BGE 重排取前 3 | 变化 |
|---|---:|---:|---:|---:|
| tune（30 题） | 0.6000 | 0.4333 | 0.5333 | +0.1000 |
| holdout（30 题） | 0.7000 | 0.4667 | 0.6333 | +0.1666 |

这说明重排在这套题上把更多 gold chunk 提到了前三名；不能据此直接断言最终生成答案也同比改善。

- tune 报告：[multidiscipline_v2_60_reranker_tune_result.md](eval_data/multidiscipline_v2_60_reranker_tune_result.md)
- holdout 报告：[multidiscipline_v2_60_reranker_holdout_result.md](eval_data/multidiscipline_v2_60_reranker_holdout_result.md)
- 逐题明细分别为对应的 `*_detail.json` 文件。

## 4. 端到端答案评测状态

- tune 集答案质量 A/B 已运行 30 题：A 为 RRF 前 3，B 为 BGE 重排后前 3。B 的正确性、证据忠实度、引用准确性平均分分别为 **1.867 / 1.933 / 1.967**，A 分别为 **1.733 / 1.900 / 1.900**（各项 0–2 分）。盲评偏好 B 14 题、A 2 题、平局 14 题；裁判标记的 3 题已人工复核，人工分单独存档。
- 当前 60 题集是正向检索题，没有经过人工确认的教材外负例，因此还不能报告拒答正确率。
- 这批 tune 题上有正向信号，但差距不大；自动均分仍按 LLM 裁判分计算，三题人工评分另列，不能直接当作线上普遍提升的证明。
- 结果摘要：[答案质量 A/B 报告](eval_data/multidiscipline_v2_60_answer_quality_tune_result.md)；[逐题答案和评分](eval_data/multidiscipline_v2_60_answer_quality_tune.json)。评分口径：[answer_eval_rubric.md](eval_data/answer_eval_rubric.md)。
- 评测脚本：[eval_answer_quality.py](eval/eval_answer_quality.py)。每题约调用 3 次 DeepSeek API。
- 脚本不经过线上 Agent 循环，不读写用户聊天历史或长期记忆。它比较的是固定上下文下的生成与裁判结果，不等于生产链路压测。
- 运行说明和续跑方式见 [scripts/README.md](README.md#答案质量-ab-评测提示)。

## 解读边界

- IVF/Flat 基准、金标 Recall 扫参、Reranker 对照测的是不同指标，不能互相替代。
- 每个 split 只有 30 题；结果是方向性证据，不代表所有用户问题上的真实线上效果。
- 当前 holdout 已用于检索/Reranker 对照；后续答案层结果应标明这一点。要得到完全未观察过的最终测试结果，需要另建一批新题。
