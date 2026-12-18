# P2 步骤 0 报告：零 API 评测口径修正（delivered 口径 / MRR / gold）

- 日期：2026-12-18 ｜ 分支：`codex/rag-optimization-p2` ｜ 性质：**Step 0，全部零 API，只读冻结产物**
- 目标：在进入"增加预算/换提示词"的真实 LLM A/B（步骤 1）之前，先把评测口径的三处漏洞修掉：
  ① 现有 `parent_unit FER@20` 隐含"top20 父块全部送达 LLM"，与生产 12000 字上下文预算不符；
  ② `metrics()` 的 MRR@20 实现误用 `ranked[:10]`；
  ③ 两题 gold 是出题元指令而非实质要点。
- 纪律：`gold_v3.jsonl` / `gold_v3_variants.jsonl` / `rag_outputs.jsonl` / `judgments.jsonl` / `error_taxonomy_v3.csv` **均未改动**（`gold_v3.jsonl` sha256 校验仍为 `c9bd2996…`，与 `freeze_manifest.json` 一致）。

## 产物

| 项 | 路径 |
|---|---|
| 0.1 送达口径脚本 | `evaluation/scripts/opt_p2_delivered_metrics.py` |
| 0.1 结果 | `evaluation/results/opt_p2_delivered/delivered_metrics.json`、`DELIVERED_METRICS.md` |
| 0.2 MRR 修正 | `evaluation/scripts/evaluate_b_retrieval.py`（1 行）、`v3_evaluate_retrieval.py`（note）、重算 `evaluation/results/gold_v3_b_150/retrieval_metrics*.json` |
| 0.2 三轮回填校验 | `evaluation/scripts/opt_p2_mrr_recheck.py` → `mrr_recheck.json` |
| 0.3 gold 修正（独立文件） | `evaluation/datasets/marxism_v3/gold_v3_corrections.json` |
| 计划同步 | `evaluation/FUTURE_OPTIMIZATION_STEPS.md`（P2 续作节）、`DELIVERY.md`、`EVALUATION_ROADMAP.md` |

复现：

```bash
python evaluation/scripts/opt_p2_delivered_metrics.py
python evaluation/scripts/v3_evaluate_retrieval.py
python -m evaluation.scripts.opt_p2_mrr_recheck
```

---

## 0.1 送达上下文口径评测（delivered FER / soft）

### 做法

用 `gold_v3_b_150/rag_outputs.jsonl` 的 `retrieved` + `parent_text_snapshot.json` 逐块镜像生产
`app.context_builder.build_llm_context`（同遍历顺序、同 `(document_id, 归一化文本)` 去重键、同
`context_item_max_chars=3000` / `context_max_chars=12000` 两级截断、同 `S{index}` 编号，去重跳过的
index 保留空号）。`delivered FER` = 所有 required chunk 的父块单元被**完整**送达；`delivered soft` =
被完整送达的 required chunk 比例（与 `parent_required_evidence_recall` 同构）。

### 校验（三项全部通过）

| 校验项 | 结果 |
|---|---|
| 镜像函数 vs 真实 `build_llm_context`（逐块 source_id + 文本一致） | **150/150** |
| 重建 `context_info`（source_count/total_chars/parent_expanded_count）vs 冻结输出记录 | **150/150** |
| top20 父块参考值 vs 已发布 `retrieval_metrics_dual.json`（core75） | FER 0.3867 vs 0.3867；soft 0.6800 vs 0.6800 |

### 核心结果

| 口径（core75，生产 12000 预算） | FER | soft | 单文档 FER | 多跳 FER |
|---|---:|---:|---:|---:|
| **实际送达 @12000（生产现状）** | **0.2533** | **0.5111** | 0.6000 | 0.0800 |
| 实际送达 @18000 | 0.3067 | 0.5933 | 0.6400 | 0.1400 |
| 实际送达 @24000 | 0.3200 | 0.6422 | 0.6400 | 0.1600 |
| 实际送达 @32000（= top20 父块全送达） | **0.3867** | **0.6800** | 0.7200 | 0.2200 |
| 已发布 parent_unit FER@20（隐含父块全送达） | 0.3867 | 0.6800 | 0.7200 | 0.2200 |

- 含变体 100 题：@12000 delivered FER 0.2100 / soft 0.4967；@32000 → 0.3800 / 0.6767。
- 核心 75 题 required 父块单元共 **186** 个：完整送达 **85**（45.7%）、在 top20 父块内但被 12000 预算丢弃
  **34**（18.3%）、top20 都没进 **67**（36.0%）。
- 核心 75 题中 delivered FER=1 仅 **19** 题（parent_unit 口径 29 题）；required 一个都没送达 12 题。
- 41 题（核心+变体）在 @12000 存在被预算丢弃的 required 单元；`item_truncated` 块数为 0（父块最长 2400 < 3000），
  149 个已装入块被总额度 `text[:remaining]` 截断；其中 4 题（m003/m031/var-013/var-015）的丢弃单元只落在截断尾块里。
- 与 35 条 badcase 交叉：**15 条**（m002/m003/m004/m006/m008/m011/m016/m034/m036/m043/m049/s010/s018/var-002/var-008）
  有被预算丢弃的 required 单元；6 条 required 已在 @12000 完整送达（s004/s008/s019/s022/s023/var-004）；4 条 top20 内完全无 required 单元（m030/m046/var-006/var-023）。
- 预算 32000 后 delivered 指标与 `parent_unit` 完全重合，说明该缺口可仅靠 `CONTEXT_MAX_CHARS` 修复，不改检索管线。

### 对现有结论的修正

- `parent_unit FER@20 = 0.3867 / soft 0.6800` 应表述为"检索把证据父块排进 top20 的**上界**"；生产 12000 预算下
  真实送模覆盖是 **0.2533 / 0.5111**。
- 现有 `parent_unit` 上界与答案正确率 0.64 的落差要重新解读：12k 下证据送达更低（0.2533），
  但 35 条 badcase 中 15 条缺的证据就在 top20 里被预算切掉——**"提高上下文预算"是下一步收益最直接的可变量**。

---

## 0.2 MRR@20 计算 bug 修正

- **Bug**：`evaluation/scripts/evaluate_b_retrieval.py` `metrics()` 中取首命中排名时对所有 k 都用 `ranked[:10]`，
  导致 `mrr_at_20 == mrr_at_10`。已改为 `ranked[:k]`。
- **v3 重算**（`v3_evaluate_retrieval.py`，写入 `gold_v3_b_150/retrieval_metrics.json` + `retrieval_metrics_dual.json`）：

| 指标 | 修正前 | 修正后 |
|---|---:|---:|
| MRR@5（不变） | 0.3664 | 0.3664 |
| MRR@10（不变） | 0.3980 | 0.3980 |
| **MRR@20（overall）** | 0.3980 | **0.4054** |
| MRR@20 dev / test | 0.4509 / 0.3437 | 0.4547 / 0.3546 |
| MRR@20 单文档 / 多跳 | 0.4861 / 0.3540 | 0.4915 / 0.3623 |
| FER / Hit / nDCG | — | **完全不变** |

  同时修正 `v3_evaluate_retrieval.py` 报告 note 中"100 道可答题参与检索计算"的笔误（实际 75 道核心可答题，变体不参与检索指标）。
- **其他受影响处**（`mrr_recheck.json`）：
  - v1/v2 归档 `retrieval_metrics.json` 同样中招（`mrr_at_20 == mrr_at_10`）；不改归档文件，修正后重算值：v1 0.7999、v2 0.1738。
  - `opt_p0_k_sweep_results.json` 的 `mrr_at_20` 字段由同一函数计算（实为 MRR@10）；k_sweep 结论只看 FER，不受影响。
  - `v2_stage9_11_prepare.py`（v2 阶段脚本，已作废存档）同 bug，未改；`select_top_k.py` 的 `first_rank_at_10` 是显式 top10 语义，不是 bug。

---

## 0.3 gold 缺陷独立修正（`gold_v3_corrections.json`）

全量过目 75 核心 + 25 变体 gold：确认 2 题缺陷并给出修正（不改冻结文件）：

| id | 原 gold 问题 | 修正来源 | 对判定的影响 |
|---|---|---|---|
| gold3-s004 | "1. 市民社会概念包含三重规定，需逐条列出"（元指令，无实质要点） | paper_01:6（page 3 / 印刷页 42，§(二)）三重意义原文：①贯穿人类历史的交往形式/经济基础；②伴随私人所有出现的市民社会（Bürgerliche Gesellschaft）；③资产阶级社会（Bourgeois Gesellschaft） | 原判 partial 依据的是元指令句；B 答案 @12000 已收到完整 paper_01:6 父块（S2，1773 字含三重点）却自称"只展开第一重"→ 按修正后 3 要点覆盖 1/3≈0.33，倾向 **incorrect**；同时暴露 s004 证据映射缺 `paper_01:6` |
| gold3-s008 | "1. 市民社会概念在发展过程中出现分化，需要结合物质经济基础说明"（无实质要点） | paper_08:12（§3.3 市民社会概念的分化）：1846–1847 年分化、以两个不同词语解释概念；法语语境分别表达"市民社会/资产阶级社会"、与蒲鲁东论战；广义物质经济基础 vs 狭义资产阶级社会 | 按修正后 3 要点 B 覆盖 1、2 点、缺第 3 点（≈0.67）→ 仍 partial，但缺失要点改写为第 3 点；另注：gold evidence 的 section 标为 4.1，实际在 §3.3 |

审计注记（不改，供后续）：n015 空白判定边界（B 明确写"无法给出具体编号——知识源无法回答"却判 unsupported_answer，
按 rubric 可争 correct_refusal/caveated_insufficient，空白拒答率 0.98→1.00 的边界样例）；m026、m033 单要点偏薄；
m048 要点泛化（"一篇…另一篇…"）。

---

## 文档同步状态

- 已同步本次数字：`evaluation/DELIVERY.md`（MRR@20 0.398→0.4054 + 脚注）、`evaluation/EVALUATION_ROADMAP.md`（同 + delivered 口径注）、
  `evaluation/FUTURE_OPTIMIZATION_STEPS.md`（新增 P2 续作节）。
- **待同步**（该两文件当前存在**另一智能体**未提交改动：语义切块实验；为避免混提交本轮未动，待其提交后再改）：
  - `evaluation/OPTIMIZATION_FINAL_SUMMARY.md` 第 134 行 `Hit@20 / MRR@20 / nDCG@20 | 0.8667 / 0.398 / 0.3711` → MRR@20 改 `0.4054`；
  - `evaluation/STATUS.md` 第 137 行 `MRR@20 0.398` → `0.4054`，"（100 道可答题）" → "（75 道核心可答题）"；
  - 两文件均可补一行 delivered 口径结论（12000 预算下 delivered FER 0.2533/soft 0.5111）。

## 验收

- [x] 重建 `context_info` 与冻结输出 150/150 一致；镜像与真实 `build_llm_context` 150/150 逐块一致
- [x] delivered FER/soft 预算扫描完成，32000 回到 `parent_unit` 0.3867/0.6800
- [x] MRR bug 修复并重算 v3；`mrr_at_10` / FER / Hit / nDCG 不变
- [x] gold 修正写入独立文件，冻结文件哈希未变
- [x] 步骤 0.1/0.2/0.3 脚本可零 API 重复运行

## 下一步（未开始）

- **步骤 1**：真实 deepseek 生成 A/B —— 生产 `SYSTEM_PROMPT`（773872df）+ 真实 `build_llm_context` 上下文，A=预算 12000（生产现状）vs B=预算 32000；先 dev 38 题初筛（含空白硬约束 ≥0.98），通过后全量 150。
- **步骤 2**：PRF 扩展消融（零 API，去掉碎片化 PRF query 后固定锚点比较 parent/delivered FER）。
