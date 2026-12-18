# RAG 评测交付说明

- 交付日期：2026-12-17
- 分支：`codex/rag-evaluation-v2`（工作区干净，全部已提交）
- 范围：三轮评测（v1 基线 / v2 作废存档 / v3 最终）+ 人工校准
- 结论摘要：v3 题库 150 题全部跑通；检索指标与答案质量见第 4 节；人工校准按稳健指标判定**通过**

本文是可独立阅读的交付入口。逐项细节见文末"文件索引"。

---

## 1. 交付了什么

对一个马克思主义文献 RAG 系统做了两轮可比评测与一轮基线评测，产出：

1. **可复现的评测题库与冻结数据**（v1 322 题、v2 322 题已作废、v3 150 题最终版）。
2. **真实 RAG 运行输出**：B 阶段调用 `deepseek-chat` 跑通全部题目，逐题保存检索与生成结果。
3. **检索层指标**：FullEvidenceRecall / Hit / MRR / nDCG，同系统跨轮可比。
4. **答案质量盲评（C 阶段）**：会话内智能体逐题语义判定，附错误归因。
5. **人工校准闭环**：盲评工作表、评分键、一致性脚本、可操作 rubric（v3）、最终判定。
6. **可视化对照表**：题目 × 标准答案 × 检索证据 × RAG 回答 × 判定总表（HTML）。

角色隔离约定：A（出题/标准答案）与 C（盲评）由本会话智能体完成、零外部 API；B（真实 RAG）调用 deepseek；所有阶段数据隔离、哈希冻结。

---

## 2. 被测系统（三轮保持一致）

| 项 | 配置 |
|---|---|
| 语料 | v1：单本《马克思主义基本原理》教材（364 页 / 657 chunks）；v2/v3：10 篇中文论文（英文文献与马原书已排除） |
| 切块 | `recursive_v3_700_100_8fd5e396f8cbb247`（700 字 / 100 重叠） |
| 检索 | BGE-small-zh-v1.5 向量 + BM25 关键词 + RRF 融合；lexical 1.0 / vector 1.5 |
| 增强 | query rewrite、PRF、coverage fusion 开启 |
| rerank | **关闭**（`reranker=none`） |
| 生成 | `deepseek-chat`，温度 0，strict grounded=true，top-K=20 |

v3 额外补了小标题元数据 `heading_index.jsonl`（73 个小节，其中 24 个为文本层混乱论文的人工主题归纳）。该元数据**只用于出题与检查，不改变 B 的切块/检索行为**——因此检索指标跨轮可比。

---

## 3. 题库与执行

| 轮次 | 题库 | 状态 | B 执行 |
|---|---|---|---|
| v1 | 300 核心（240 可答 + 60 空白）+ 22 变体 = 322 | 基线，完成 | 完成，哈希冻结 |
| v2 | 60 单文档 + 180 多跳 + 60 空白 + 22 变体 = 322 | **作废存档**（提问为半截句、不自然） | 完成 |
| v3 | 125 核心（单文档概括 25 / 跨文档 50 / 空白 50）+ 25 口语变体 = 150 | **最终版** | 150/150 成功、0 失败、108.48s、均 2977ms |

v3 出题口径（针对 v2 的缺陷重建）：完整自然问句、概括性/对比性、依据小标题找答案、重点考察跨文档检索。分集 dev 51 / test 49 / adversarial 50；`allowed_document_ids` 覆盖全 10 篇（全干扰设计）。口语变体按 `source_seed_id` 与真实题严格配对。

执行分工：A/C 零外部 API（会话内智能体），B 是唯一调用 deepseek 的阶段。

---

## 4. 结果

### 4.1 检索指标（同系统、跨轮干净可比）

| 指标 | v1（单本教材） | v2（作废） | v3（10 篇中文论文，150 题） |
|---|---:|---:|---:|
| FullEvidenceRecall@20 | 0.9042 | 0.3417 | **0.2533** |
| Hit@20 | 0.9917 | 0.7042 | **0.8667** |
| MRR@20 | — | — | **0.4054** |
| nDCG@20 | 0.7922 | 0.2405 | **0.3711** |

> MRR 口径修正（2026-12-18，P2 步骤 0.2）：原 `metrics()` 对每个 k 都按 `ranked[:10]` 找首命中（`mrr@20 == mrr@10`），v3 重算后 MRR@20 0.398→0.4054（MRR@10 仍 0.398，FER/Hit/nDCG 不变）；v1/v2 归档文件未动（同 bug，修正值 v1 0.7999 / v2 0.1738）。详见 `results/opt_p2_delivered/STEP0_REPORT.md`。

**双口径补充（2026-12-17）**：上表 FER 为 strict（chunk_id 严格匹配）。生产开启 `context_expand_parent`，检索块的父块文本会完整进 LLM，故新增 parent_unit 口径（required chunk 与检索块同属一个父块单元即视为证据送达，确定性判定）：

| FER@20 | v3 整体 | 单文档 | 多跳 |
|---|---:|---:|---:|
| strict | 0.2533 | 0.6000 | 0.0800 |
| parent_unit | **0.3867** | 0.7200 | 0.2200 |

strict 与 parent 的差距说明 chunk_id 指标低估了真实证据覆盖（多跳题尤甚 0.08→0.22），也是答案正确率 0.64 远高于 strict FER 0.25 的原因。详见 `retrieval_metrics_dual.json` 与 `opt_p0_k_sweep/EXPERIMENT_REPORT.md`。跨轮对照须用同口径。

解读：v3 相对 v1 下降，主因是**语料与题型同时变难**——从单本文档的事实问答，变成 10 篇论文间的概括/对比/多跳。Hit@20 仍有 0.8667（大体能找到相关内容）。v2 数字仅供存档，不参与结论。

### 4.2 答案质量（C 会话内语义复核）

| 分组 | n | 正确率 | Wilson 95% CI |
|---|---:|---:|---|
| 核心可答题 | 75 | 0.6400 | 0.527–0.739 |
| 空白题正确拒答 | 50 | 0.9800 | 0.895–0.997 |
| 口语变体 | 25 | 0.7200 | 0.524–0.857 |

判定分布：correct 66 / partially_correct 30 / refusal 4 / correct_refusal 49 / unsupported_answer 1。
错误归因：要点覆盖不完整 30、可答题误拒答 4、空白题被无据作答 1（明细 `error_taxonomy_v3.csv`）。跨文档题正确率明显低于单文档概括题，是当前主要短板。

### 4.3 人工校准

流程：分层抽样 20 题（15 可答题六维评分 + 5 空白题拒答判定）→ 盲评工作表 → 1 名评审回收 → 一致性计算 → 修订 rubric → 重评 → 定稿。

| 指标 | 修订前 | 重评后 |
|---|---:|---:|
| 可答题判定一致 | 0.6（9/15） | **0.8（12/15）** |
| 相邻一致率（±1） | 0.764 | **0.8315** |
| 完全六维一致 | 0.3596 | 0.3371 |
| 空白题判定一致 | 1.0 | 1.0 |
| 六维 QWK | 0.1123 | 0.159 |

**关键修订**：新增 `scoring_rubric_v3.md`，给出可操作判定边界（要点覆盖率 ≥0.85=correct / 0.5–0.85=partial / <0.5=incorrect），并强制六维逐维独立打分，废止旧的"判定套分"（旧版判 correct 就整套 4–5、判 partial 就整套 3，导致方差塌缩）。

**最终判定：校准通过（单人，稳健指标口径）**。采用三项稳健指标验收，全部达标：判定一致 0.8≥0.75、空白题 1.0≥0.90、相邻一致 0.8315≥0.80。QWK 0.159 不采用——诊断显示观察分歧 1.337 **小于**随机期望分歧 1.590，89 个分数中 76 个落在 4–5 分，单人校准下该指标失真，不作否决项也不作统计推断。完整结论见 `inter_rater_agreement_v3.json` 的 `final_verdict`。

---

## 5. 过程中修复的关键问题

| 问题 | 处理 |
|---|---|
| v2 提问为半截句（如"想主义对市民社会的理解发生了"）、不自然 | 判定 v2 作废，仅存档；v3 按小标题概括/对比口径重建，附 10 道样例供业务方确认 |
| v3 索引无小标题结构 | 新增 `v3_build_heading_index.py`，从 PDF 文本层抽标题 + 人工归纳，338/348 chunks 回填 `heading_path` |
| 证据→chunk 映射过粗（整页 chunk 都标必含，FER 被压到 0.0667） | 按证据句定位到单一 chunk，FER 回到 0.2533 |
| C 字面关键词判定对概括/对比题失灵（核心正确率一度 0%） | 改为会话内逐题语义复核，覆盖字面判定 |
| B 跑到 115 题时 deepseek 余额耗尽 | 用 cache 断点续跑补齐 35 题，最终 150/150；一度按用户要求裁剪为 115 题，余额恢复后从 git 恢复完整题库 |
| 预览面板拦截网页下载，评审无法导出 JSON | 表单加「显示评分结果（复制文本）」降级按钮，评分由粘贴回收 |
| rubric 无判定边界、C 判定套分致 QWK 失真 | rubric v3 + 重评，判定一致 0.6→0.8 |

---

## 6. 口径、限制与后续

- **跨轮答案质量不可直接比**：v1/v2/v3 的 C 口径不同（逐题语义打分 / 证据句覆盖 / 要点关键词覆盖）；检索指标定义一致、干净可比。
- **v3 检索下降不等于系统退步**：语料从 1 本教材变为 10 篇论文、题型从单文档事实变为跨文档概括对比，难度不同。
- **人工校准为单人**：结论基于稳健指标、不含评审间一致性；若要严格统计推断需第二份独立评分。
- **8 篇 PDF 字间空格**导致分词退化，是语料属性带来的额外混杂因素，已在归因报告中单列。

建议的下一步优化方向（未执行）：rerank 重排、扩大候选池、上下文压缩、针对多跳的分块与证据聚合策略。所有优化应在独立目录实验，不触碰已冻结结果。

---

## 7. 复现路径

B 阶段（唯一外部 API 调用，按 cache 断点续跑）：

```bash
python evaluation/scripts/run_b_eval.py \
  --workspace-id 4d51dd35-0c0b-40b2-8d14-fcb31c67597e \
  --run-id gold_v3_b_150 \
  --dataset-dir evaluation/datasets/marxism_v3 \
  --questions evaluation/datasets/marxism_v3/questions_blind_all.jsonl \
  --top-k 20
```

下游按序：

```bash
python evaluation/scripts/build_parent_snapshot.py        # 父块单元快照（首次/索引变更后）
python evaluation/scripts/v3_evaluate_retrieval.py        # 检索指标（strict + parent_unit 双口径）
python evaluation/scripts/v3_prepare_c.py                 # 盲评包 + 冻结校验
python evaluation/scripts/v3_c_judge_v2.py                # 字面判定（基线）
python evaluation/scripts/v3_c_review_150.py              # 会话内语义复核
python evaluation/scripts/v3_finalize.py                  # 汇总报告 + 对照表
python evaluation/scripts/v3_build_human_calibration.py   # 20 题人工校准表
python evaluation/scripts/v3_compute_agreement.py         # 一致性（校准回收后）
```

冻结清单：`evaluation/datasets/marxism_v3/freeze_manifest.json`（题库 125 + 变体 25 的 SHA-256）。v1/v2 冻结产物未改动。

---

## 8. 文件索引

| 类别 | 路径 |
|---|---|
| 本说明 | `evaluation/DELIVERY.md` |
| 状态/计划 | `evaluation/STATUS.md`、`ROUND3_REBUILD_PLAN.md`、`ROUND2_PLAN.md`、`EXECUTION_PLAN.md` |
| 最终报告 | `evaluation/results/ROUND3_SUMMARY.md`、`ROUND1_SUMMARY.md`、`ROUND2_SUMMARY.md`（作废存档） |
| 对照总表 | `evaluation/results/c_in_session_judge_v3/ABC_对照总表.html` |
| 题库与冻结 | `evaluation/datasets/marxism_v3/`、`freeze_manifest.json`、`heading_index.jsonl` |
| B 输出 | `evaluation/results/gold_v3_b_150/rag_outputs.jsonl`、`retrieval_metrics.json`、`run_summary.json` |
| C 判定 | `evaluation/results/c_in_session_judge_v3/judgments.jsonl`、`judge_summary.json` |
| 错误归因 | `evaluation/results/error_taxonomy_v3.csv`、`comparison_v3.json` |
| 校准材料 | `.../human_calibration/`：盲评表、评分键、`v3` rubric、回收 JSON、`inter_rater_agreement_v3.json` |
| Rubric | `evaluation/configs/scoring_rubric_v3.md`（v3 修订版）、`scoring_rubric_v1.md`（旧版） |
| 关键脚本 | `evaluation/scripts/`：B 运行、检索评测、C 准备/判定/复核、汇总、校准、一致性各脚本 |
| 出题样例 | `evaluation/A_REBUILD_QUESTION_SAMPLES_10.md`（10 道跨文档样题及小标题依据） |
