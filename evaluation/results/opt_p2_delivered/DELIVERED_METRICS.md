# P2 步骤 0.1：送达上下文口径评测（delivered FER / soft）

- 日期：2026-12-18 ｜ 零 API，只读冻结产物 ｜ 分支 `codex/rag-optimization-p2`
- 脚本：`evaluation/scripts/opt_p2_delivered_metrics.py` ｜ 数据：`delivered_metrics.json`

## 一、口径与校验

现有 `parent_unit FER@20` 假设 top20 检索块的父块全部送达 LLM；生产 `build_llm_context`（`context_max_chars=12000`、`context_item_max_chars=3000`、`context_expand_parent=true`）按检索顺序贪心装入父块，预算耗尽即丢弃尾部块。

本脚本用 `rag_outputs.jsonl` 的 `retrieved` + `parent_text_snapshot.json` 重建每一题的送模上下文：

| 校验项 | 结果 |
|---|---|
| 镜像函数 vs 真实 `build_llm_context`（逐块 source_id/文本一致） | 150/150 |
| 重建 `context_info`（source_count/total_chars/parent_expanded_count）vs 冻结输出记录 | 150/150 |
| 重建 top20 父块参考值 vs 已发布 `retrieval_metrics_dual.json`（core75） | FER 0.3867 vs 0.3867；soft 0.68 vs 0.68 |

口径：`delivered FER` = 所有 required chunk 的父块单元被**完整**送达；`delivered soft` = 被完整送达的 required chunk 比例。

## 二、预算扫描（预算 = context_max_chars，item 预算固定 3000）

| 预算 | core75 FER | core75 soft | 含变体100 FER | 含变体100 soft | 单文档25 FER | 多跳50 FER |
|---|---:|---:|---:|---:|---:|---:|
| 12,000 | 0.2533 | 0.5111 | 0.21 | 0.4967 | 0.6 | 0.08 |
| 18,000 | 0.3067 | 0.5933 | 0.28 | 0.5833 | 0.64 | 0.14 |
| 20,000 | 0.32 | 0.6133 | 0.29 | 0.605 | 0.64 | 0.16 |
| 24,000 | 0.32 | 0.6422 | 0.32 | 0.6417 | 0.64 | 0.16 |
| 32,000 | 0.3867 | 0.68 | 0.38 | 0.6767 | 0.72 | 0.22 |
| 40,000 | 0.3867 | 0.68 | 0.38 | 0.6767 | 0.72 | 0.22 |
| 48,000 | 0.3867 | 0.68 | 0.38 | 0.6767 | 0.72 | 0.22 |
| 不限（top20 父块全送达） | 0.3867 | 0.68 | 0.38 | 0.6767 | 0.72 | 0.22 |

## 三、生产 @12000 口径结果

| 分组 | n | delivered FER | delivered soft |
|---|---:|---:|---:|
| 核心可答题 | 75 | 0.2533 | 0.5111 |
| 口语变体 | 25 | 0.08 | 0.4533 |
| 全部可答（核心+变体） | 100 | 0.21 | 0.4967 |
| 单文档题（核心） | 25 | 0.6 | 0.7133 |
| 多跳题（核心） | 50 | 0.08 | 0.41 |

核心 75 题 required 父块单元共 **186** 个：完整送达 **85**（45.7%），在 top20 父块内但被 12000 预算丢弃 **34**（18.3%），top20 都没进 **67**（36.0%）。

核心 75 题中：delivered FER=1 共 19 题；required 一个都没送达 12 题；存在被预算丢弃单元的 29 题。

注：`delivered` 只计**完整送达**的父块。12000 预算下 150 题共 149 个已装入块被 `text[:remaining]` 截断（`item_truncated` 块数 0，父块最长 2400 字 < item 预算 3000）；其中只有 4 题的被丢弃单元完全落在截断的尾块里（gold3-m003（送达 1396/2400 字）、gold3-m031（送达 106/1757 字）、gold3-var-013（送达 423/2000 字）、gold3-var-015（送达 2124/2162 字）），其余被丢弃单元在更靠后的块里、完全未进上下文。

## 四、@12000 被预算丢弃的题目清单（required 单元在 top20 父块内但未完整送达）

| id | 组 | 题型 | badcase | required | 送达@12k | 被预算丢弃 |
|---|---|---|---|---:|---:|---:|
| gold3-m007 | core | multihop | 否 | 3 | 1 | 2 |
| gold3-m011 | core | multihop | 是(partially_correct) | 3 | 0 | 2 |
| gold3-m043 | core | multihop | 是(partially_correct) | 3 | 1 | 2 |
| gold3-s002 | core | single_doc_fact | 否 | 3 | 1 | 2 |
| gold3-s005 | core | single_doc_fact | 否 | 3 | 0 | 2 |
| gold3-var-016 | variant | multihop | 否 | 3 | 1 | 2 |
| gold3-var-024 | variant | multihop | 否 | 3 | 1 | 2 |
| gold3-m002 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m003 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m004 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m006 | core | multihop | 是(partially_correct) | 3 | 0 | 1 |
| gold3-m008 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m010 | core | multihop | 否 | 3 | 0 | 1 |
| gold3-m016 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m021 | core | multihop | 否 | 3 | 2 | 1 |
| gold3-m026 | core | multihop | 否 | 2 | 1 | 1 |
| gold3-m028 | core | multihop | 否 | 3 | 2 | 1 |
| gold3-m031 | core | multihop | 否 | 3 | 2 | 1 |
| gold3-m032 | core | multihop | 否 | 3 | 1 | 1 |
| gold3-m034 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m036 | core | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-m040 | core | multihop | 否 | 3 | 1 | 1 |
| gold3-m042 | core | multihop | 否 | 3 | 0 | 1 |
| gold3-m044 | core | multihop | 否 | 2 | 1 | 1 |
| gold3-m049 | core | multihop | 是(partially_correct) | 2 | 0 | 1 |
| gold3-m050 | core | multihop | 否 | 3 | 1 | 1 |
| gold3-s007 | core | single_doc_fact | 否 | 2 | 1 | 1 |
| gold3-s010 | core | single_doc_fact | 是(partially_correct) | 2 | 0 | 1 |
| gold3-s011 | core | single_doc_fact | 否 | 2 | 1 | 1 |
| gold3-s018 | core | single_doc_fact | 是(refusal) | 2 | 0 | 1 |
| gold3-s024 | core | single_doc_fact | 否 | 2 | 0 | 1 |
| gold3-var-002 | variant | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-var-007 | variant | multihop | 否 | 3 | 1 | 1 |
| gold3-var-008 | variant | multihop | 是(partially_correct) | 3 | 1 | 1 |
| gold3-var-010 | variant | multihop | 否 | 3 | 0 | 1 |
| gold3-var-011 | variant | single_doc_fact | 否 | 2 | 1 | 1 |
| gold3-var-012 | variant | single_doc_fact | 否 | 2 | 1 | 1 |
| gold3-var-013 | variant | single_doc_fact | 否 | 2 | 0 | 1 |
| gold3-var-015 | variant | multihop | 否 | 3 | 2 | 1 |
| gold3-var-020 | variant | multihop | 否 | 2 | 1 | 1 |
| gold3-var-021 | variant | multihop | 否 | 3 | 2 | 1 |

## 五、与错误归因（error_taxonomy_v3.csv）交叉

- 归因表 35 条 badcase 中，**15** 条存在被 12000 预算丢弃的 required 父块单元：gold3-m002, gold3-m003, gold3-m004, gold3-m006, gold3-m008, gold3-m011, gold3-m016, gold3-m034, gold3-m036, gold3-m043, gold3-m049, gold3-s010, gold3-s018, gold3-var-002, gold3-var-008
- 所有 required 单元在 @12000 已完整送达的 badcase（归因于生成组织而非证据送达）：gold3-s004, gold3-s008, gold3-s019, gold3-s022, gold3-s023, gold3-var-004
- top20 内一个 required 单元都没有的 badcase（检索侧缺口）：gold3-m030, gold3-m046, gold3-var-006, gold3-var-023

## 六、结论

- 生产 12000 预算下，core75 的真实送达覆盖是 **FER 0.2533 / soft 0.5111**；而已发布 parent_unit FER@20=0.3867/soft=0.68 隐含 top20 父块全送达（预算不限时 FER 0.3867 / soft 0.68）。
- 也就是说：现有 parent_unit 指标衡量的是"检索排序把证据父块排进 top20 的上限"，不等于"证据真的进了 LLM"；12000 预算下尾部块被丢弃，是"检索已命中但送模缺失"的直接缺口。
- 预算提到 32000 时 core75 delivered FER/soft 回到与 parent_unit@20 相同（top20 父块全部可送达），说明该缺口可仅靠调整 `CONTEXT_MAX_CHARS` 修复，不需要改检索管线（验证见 `FUTURE_OPTIMIZATION_STEPS.md` 步骤 1 的生成 A/B）。

