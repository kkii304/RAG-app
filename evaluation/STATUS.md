# RAG 评测执行状态

更新时间：2026-12-13

| 阶段 | 状态 | 结果 |
|---|---|---|
| 0. 范围与口径冻结 | 完成 | 严格拒答、全必需证据、同模型试点、人工校准 |
| 1. 语料与 OCR 审计 | 完成 | 364 页，正文 OCR 通过，1 个已确认空白页 |
| 2. chunk 与稳定证据映射 | 完成 | 657 chunks，363 个内容页全覆盖 |
| 3. 10 个种子问答 | 完成 | 业务方已确认，10/10 证据 chunk 已映射 |
| 4. 50 题试点 | 完成 | 业务方已确认；10 道空白题辅助验证均不可回答 |
| 5. 300 题正式候选集 | 完成 | 120 单 chunk、120 多 chunk、60 空白；22 个口语变体 |
| 6. gold 审计与冻结 | 候审 | 自动审计通过，等待业务方确认并冻结 |
| 7. 数据划分与盲化 | 未开始 |  |
| 8. B 真实 RAG 运行 | 未开始 |  |
| 9. 检索评测 | 未开始 |  |
| 10. 生成与引用评测 | 未开始 |  |
| 11. C 盲评 | 未开始 |  |
| 12. 人工校准 | 未开始 |  |
| 13. 配置对比与错误归因 | 未开始 |  |
| 14. 统计报告与发布判断 | 未开始 |  |

## 当前门禁

300 题 gold 已完成自动证据审计和空白题验证，现在需要业务方审核：

- `evaluation/datasets/marxism_v1/gold_300_review_single.md`
- `evaluation/datasets/marxism_v1/gold_300_review_multi.md`
- `evaluation/datasets/marxism_v1/gold_300_review_blank.md`
- `evaluation/datasets/marxism_v1/gold_variants_20_30_candidate.jsonl`
- `evaluation/datasets/marxism_v1/gold_300_audit.json`

业务方确认后才能冻结 test 集并进入 B 的真实 RAG 运行阶段。
