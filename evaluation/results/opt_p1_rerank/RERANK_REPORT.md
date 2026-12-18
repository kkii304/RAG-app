# P1 语义 rerank 干净 A/B 结果

模型：`bge-reranker-base`（本地，SHA 校验通过）；加载 4.9s；逐 query rerank 延迟 p50 5.4619s / p95 12.5633s。

固定冻结检索候选池 top20（75 道可答题），唯一变量=cross-encoder 重排。

## 双口径对比（top20）

| 分组 | 口径 | baseline | rerank | Δ |
|---|---|---:|---:|---:|
| overall | parent_fer@20 | 0.3867 | 0.3867 | +0.0 |
| overall | strict_fer@20 | 0.2533 | 0.2533 | +0.0 |
| overall | ndcg@20 | 0.4485 | 0.4928 | +0.0443 |
| overall | parent_soft_recall@20 | 0.68 | 0.68 | +0.0 |
| single_doc | parent_fer@20 | 0.72 | 0.72 | +0.0 |
| single_doc | strict_fer@20 | 0.6 | 0.6 | +0.0 |
| single_doc | ndcg@20 | 0.6314 | 0.6381 | +0.0067 |
| single_doc | parent_soft_recall@20 | 0.8667 | 0.8667 | +0.0 |
| multihop | parent_fer@20 | 0.22 | 0.22 | +0.0 |
| multihop | strict_fer@20 | 0.08 | 0.08 | +0.0 |
| multihop | ndcg@20 | 0.3571 | 0.4202 | +0.0631 |
| multihop | parent_soft_recall@20 | 0.5867 | 0.5867 | +0.0 |

- parent FER@20 由 0→1 的题：0；1→0 的题：0

## 验收判定

- parent FER@20 提升：❌
- nDCG@20 提升：✅
- 单文档题不回退：✅
- **总判定：未通过**
