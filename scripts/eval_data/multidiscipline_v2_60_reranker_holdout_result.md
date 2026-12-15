# Reranker 离线对照结果

- 索引：`data\vectors\versions\20261214_060722_597303\index`
- document_id：`bfc02f25-c1ec-4a0f-86cf-6aeb9ce331e2`
- user_id：`8`
- 教材 chunk 数：17226
- 数据集 split：`holdout`
- 题数：30
- 向量阈值：0.25
- 每路候选数：10
- RRF 融合候选上限：10
- 最终返回数：3
- 重排模型：`BAAI/bge-reranker-v2-m3`
- 执行耗时：259.34 秒

| 指标 | Recall |
|---|---:|
| RRF 候选池 Recall@10 | 0.7000 |
| 不重排：RRF 直接取前 3 条 | 0.4667 |
| 重排：CrossEncoder 取前 3 条 | 0.6333 |

逐题排名和命中情况见 [multidiscipline_v2_60_reranker_holdout_detail.json](multidiscipline_v2_60_reranker_holdout_detail.json)。
