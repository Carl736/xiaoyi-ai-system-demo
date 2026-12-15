# Scripts

按用途分为三个目录，评测数据集中放在 `eval_data/`。

## 目录

- `eval/`：离线检索扫参、Reranker 对照、IVF 与 Flat 性能基准。
- `index/`：手动构建候选索引、发布索引版本、回滚索引。
- `diagnostics/`：当前活动索引的本地检索诊断。
- `eval_data/`：多学科 v2 输入题集、重映射金标、报告和逐题明细。

## 常用命令

以下命令都从项目根目录执行。

```powershell
# 混合检索参数扫参（tune 集，离线）
.\.venv\Scripts\python.exe -m scripts.eval.eval_sweep

# RRF 与 BGE Reranker 对照（tune 集，离线检索）
.\.venv\Scripts\python.exe -m scripts.eval.eval_reranker

# RRF 与 BGE 重排的答案质量 A/B（默认 tune；会调用 DeepSeek API）
.\.venv\Scripts\python.exe -m scripts.eval.eval_answer_quality

# IVF 与同语料 Flat 性能对照（默认 holdout）
.\.venv\Scripts\python.exe -m scripts.eval.benchmark_ivf_vs_flat

# 构建 IVF 候选索引
.\.venv\Scripts\python.exe -m scripts.index.rebuild_ivf_candidate

# 发布指定的已验证索引版本
.\.venv\Scripts\python.exe -m scripts.index.activate_index VERSION_ID

# 回滚到上一活动索引版本
.\.venv\Scripts\python.exe -m scripts.index.rollback_index

# 检查当前活动索引的教材检索
.\.venv\Scripts\python.exe -m scripts.diagnostics.diag_retrieval
```

## 答案质量 A/B 评测提示

`eval_answer_quality` 每道题会分别生成 A/B 答案，再调用一次 LLM 裁判，约 **3 次 API 请求/题**；默认 tune 为 30 题，完整运行约 90 次请求。它默认使用当前活动索引、v2 数据集、阈值 0.25、RRF 候选 10 块、最终上下文 3 块。脚本不写用户对话历史或长期记忆。

确认开始后从项目根目录运行上面的命令。中断后，使用同一命令并加 `--resume` 续跑；脚本会校验数据集、索引和参数指纹，不一致时拒绝混合结果。要评 holdout 时显式传 `--split holdout`，建议先人工确认 tune 的评分口径。

默认输出在 `eval_data/multidiscipline_v2_60_answer_quality_tune.md` 和对应 `.json` 明细。LLM 裁判只做初筛，需人工复核的题会在明细中标记；当前题集没有负例，所以不计算拒答正确率。

## 评测结果

汇总见 [evaluation_results.md](evaluation_results.md)。原始逐题排名和报告保存在 `eval_data/`。
