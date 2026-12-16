# RAG 评测执行状态

更新时间：2026-12-13

| 阶段 | 状态 | 结果 |
|---|---|---|
| 0. 范围与口径冻结 | 完成 | 严格拒答、全必需证据、同模型试点、人工校准 |
| 1. 语料与 OCR 审计 | 完成 | 364 页，正文 OCR 通过，1 个已确认空白页 |
| 2. chunk 与稳定证据映射 | 完成 | 657 chunks，363 个内容页全覆盖 |
| 3. 10 个种子问答 | 完成 | 业务方已确认，10/10 证据 chunk 已映射 |
| 4. 50 题试点 | 完成 | 业务方已确认；10 道空白题辅助验证均不可回答 |
| 5. 300 题正式候选集 | 完成 | 业务方已确认；22 个口语变体 |
| 6. gold 审计与冻结 | 完成 | 300 题通过审计并冻结 |
| 7. 数据划分与盲化 | 完成 | dev/test 各 120，adversarial 60；证据重叠 0 |
| 8. B 真实 RAG 运行 | 完成 | 322/322 成功，0 失败 |
| 9. 检索评测 | 完成 | 240 道可回答核心题指标已冻结 |
| 10. 生成与引用评测 | 完成 | C 阶段盲评已覆盖（240 核心 + 60 空白 + 22 变体） |
| 11. C 盲评 | 完成 | 322/322 已评；`c_in_session_judge/`，冻结哈希未变 |
| 12. 人工校准 | 准备就绪，待真人评分 | 已生成盲评工作表（65 题，去重编号/隐藏 C 判定）+ 一致性脚本；待评审导出 JSON |
| 13. 配置对比与错误归因 | 待办 | 已有错误归因；严格配对退化率因缺 seed 基线不可算 |
| 14. 统计报告与发布判断 | 待办 | 统计报告已出；发布判断待人工校准后定 |

## 当前阶段

C 盲评已完成。由于环境中唯一配置的 LLM 是 B 的生成模型 `deepseek-chat`，
为满足盲评隔离未复用；C 由会话内新评测智能体（in-session-evaluator）直接
按盲评包评分，prompt 为 `c_judge_prompt_v1`（SHA-256 见 config.json）。

阶段 12 准备：`evaluation/results/c_in_session_judge/human_calibration/`
- `calibration_blind_form.html` — 真人盲评工作表（65 题，R01–R65 随机编号，隐藏 B 身份与 C 判定）
- `calibration_key.json` — 序号映射（评审员勿看）
- 回收评审 JSON 后运行 `python evaluation/scripts/c_compute_agreement.py` 算 QWK/ICC

结果：`evaluation/results/c_in_session_judge/`
- 核心题 240：严格正确率 0.9042（Wilson 95% CI 0.8603–0.9353）
- 单 chunk 0.9583 vs 多 chunk 0.8500；dev 0.8833 vs test 0.9250
- 空白题 60：100% 正确拒答，0 幻觉
- 口语变体 22：可答 20 题严格正确率 0.75（较核心题 -15.4pp）；2 题正确拒答

B 交付清单和哈希：

`evaluation/results/gold_v1_b/b_handoff_manifest.json`

B 交付清单和哈希：

`evaluation/results/gold_v1_b/b_handoff_manifest.json`

完整交接文档：

`evaluation/handoff/README.md`

---

## 第二轮（v2）执行状态

更新时间：2026-12-16 ｜ 分支：`codex/rag-evaluation-v2` ｜ 方案：`evaluation/ROUND2_PLAN.md`

角色分工（用户已定）：A、C 由会话内智能体执行（零 API）；B 继续调 `deepseek-chat`。

| 阶段 | 状态 | 结果 |
|---|---|---|
| 0–2. 范围冻结 / 语料解析 / 切块索引 | 完成 | 10 篇中文论文、103 页、348 chunks；51 页抽检无扫描页；`decisions_stage0.json`、`corpus_audit.json` |
| 3–7. A 构造 gold_v2 并冻结 | 完成 | 300 题 + 22 变体；跨文档多跳 180（120 跨文档 + 60 消歧）；`validate_dataset: valid=true` |
| 8. B 真实 RAG 运行 | 完成 | 322/322，0 失败，704s；本轮唯一调用 deepseek 的阶段 |
| 9–11. 检索评测 + C 盲评 | 完成 | 322 条判定；`c_in_session_judge_v2/`，冻结哈希未变 |
| 12. 人工校准 | **作废（随 v2 A 部分一起）** | 116 题分层样本 + 盲评工作表 + QWK/ICC 脚本；应用户要求另出 20 题精简版 |
| 13. 错误归因与配置对比 | 完成 | `error_taxonomy.csv`、`comparison.json`、`regression_report.md` |
| 14. 统计报告 | 完成 | `judge_summary.json`、`ROUND2_SUMMARY.md`、`ABC_对照总表.html` |

第二轮核心结果（详见 `evaluation/results/ROUND2_SUMMARY.md`）：
- 核心题严格正确率 0.1583（Wilson 95% CI 0.1176–0.2099）；单 chunk 0.55 / 多 chunk 0.0278
- 空白题 60 道 100% 正确拒答、0 幻觉；变体配对退化率 +0.05（20 对，可严格配对）
- FullEvidenceRecall@20 = 0.3417（第一轮 0.9042），Hit@20 = 0.7042，nDCG@20 = 0.2405
- 主要归因：可答题误拒 91、召回/排序失败 80、上下文覆盖不足 49

注意：v2 的 C 采用确定性证据覆盖映射（可复现），与 v1 会话内逐题语义打分口径不同，
答案质量跨轮绝对值不可直接比较；干净的对照是程序计算的检索指标。
8 篇 PDF 的字间空格文本层是语料属性带来的额外混杂因素，已在归因报告中单列。

## v2 评测作废声明（2026-12-16，用户判定）

用户发现 A 部分题目存在语义不明：题目锚点是从证据句机械截取的半截句
（如「在论述『想主义对市民社会的理解发生了』时…」），且提问方式不符合真实习惯。
用户要求重新调整 A 部分问答对，**以上这部分测试作废**。

- 作废对象（当前理解，待用户确认范围）：`gold_v2.jsonl` / 变体 / 问题集及其下游
  B/C/D 评测、人工校准与由其得出的发布判断；已提交产物一律保留为存档，不删不改，
  不再作为基线或发布依据。
- 保留可复用：10 篇中文论文语料、切块索引、评测脚本、盲评隔离与统计方法、错误归因方法。
- 新的出题原则：完整自然语言问句、概括性/对比性、依据**小标题划分**定答案范围、
  答案分布于多文档；样题见 `evaluation/A_REBUILD_QUESTION_SAMPLES_10.md`（10 道，待检查）。
- **根因**：`chunk_manifest.jsonl` 中 348 个 chunk 的 `heading_path` 全部为空，
  索引没有小标题结构，导致出题只能回退到"截取句子片段"。重建 A 需先补小标题识别与索引。

阶段 12 精简版（2026-12-16，现已随 v2 作废）：116 题样本过多，改由评审评 20 题分层子集。
生成脚本 `evaluation/scripts/v2_build_calibration_20.py`（seed 2026121620）；
`human_calibration/calibration_blind_form_20.html`（R01–R20）+
`calibration_key_20.json` + `calibration_20_selection.md`。
20 题覆盖全部 7 个分层、dev/test/adversarial、16 道可答题（六维）+ 4 道空白/拒答题；
表单仍隐藏 C 判定/分数、B 身份与分层标签。一致性计算用
`python evaluation/scripts/v2_compute_agreement.py --set 20`，不与原 116 题版混用。

## 第二轮重跑（v3）试点状态

更新时间：2026-12-16 ｜ 分支：`codex/rag-evaluation-v2` ｜ 方案：`evaluation/ROUND3_REBUILD_PLAN.md`
用户确认 10 道样题风格后，要求"先按试点跑完，结果出来再决定扩容"。

| 阶段 | 状态 | 结果 |
|---|---|---|
| 0-2. 方案 / 小标题索引 | 完成 | 73 个小节（49 自动 + 24 人工归纳），338/348 chunks 有 heading_path；不改 B 的切块/检索行为 |
| 3-7. A 重建 gold 并冻结 | 完成 | 60 题试点：单文档概括 10 / 跨文档 20 / 空白 20 + 变体 10；自然问句、依据小标题、跨文档；冻结哈希在 v3/freeze_manifest.json |
| 8. B 真实 RAG | 完成 | 60/60 成功、0 失败、191.81s；唯一调用 deepseek 的阶段 |
| 9. 检索评测 | 完成 | FER@20 0.2333 / Hit@20 0.9 / nDCG@20 0.367（证据映射已修正为句子级单 chunk） |
| 10-11. C 盲评 | 完成 | 会话内语义复核覆盖字面判定；核心正确率 0.5667、空白拒答 1.0、变体 0.5 |
| 12-14. 汇总/可视化/校准 | 完成 | ROUND3_SUMMARY.md、comparison_v3.json、ABC_对照总表.html、20 题盲评表 |

关键结果（60 题试点，采样误差大，不作发布判断）：
- 检索：FullEvidenceRecall@20 0.2333、Hit@20 0.9、MRR@20 0.4002、nDCG@20 0.367；dev/test 分组见 retrieval_metrics.json。
- 答案质量（会话内语义判定）：核心 17/30 正确、13/30 部分正确；空白 20/20 正确拒答；变体 5/10 正确。
- 与 v1 对照需谨慎：v1/v2/v3 的 C 口径不同，绝对分不可直接比；检索指标干净可比。
- 产出目录：`datasets/marxism_v3/`、`results/gold_v3_b/`、`results/c_in_session_judge_v3/`。
- 待用户决定：是否按同一规则扩容到 322 题正式版；人工校准 20 题（calibration_blind_form_v3.html）回收后算 QWK。

## v3 扩展到 150 题（用户："按这个规则扩展到150题即可，不需要322题"）

更新时间：2026-12-16 ｜ 题库 `marxism_v3/` 已由 60 题扩展为 150 题（125 核心 + 25 变体）。

| 阶段 | 状态 | 结果 |
|---|---|---|
| A 扩展+冻结 | 完成 | 25 单文档 / 50 跨文档 / 50 空白 + 25 变体；跨文档门禁全通过、关键词零缺失；证据映射句子级单 chunk；冻结哈希已更新 |
| 8. B 真实 RAG | **部分完成（外部阻塞）** | 115/150 成功；第 116 题起 deepseek 返回 402 Insufficient Balance，35 题失败。**核心可答题 75/75 全部完成**，缺的是 n040–n050 与大部分变体 |
| 9. 检索评测 | 完成（基于 75 道可答题） | FER@20 0.2533 / Hit@20 0.8667 / MRR@20 0.398 / nDCG@20 0.3711 |
| 10-11. C 盲评 | 完成（基于 115 题） | 会话内语义复核；核心正确率 0.64（48/75）、空白拒答 0.9744（38/39）、变体 1/1 |
| 12-14. 汇总 | 完成 | ROUND3_SUMMARY.md、comparison_v3.json、ABC_对照总表.html、20 题校准表 |

**重要阻塞与续跑方式**：deepseek 账户余额耗尽，非代码/数据问题。B 脚本已有 cache 断点续跑机制，
充值后直接重跑：
`python evaluation/scripts/run_b_eval.py --workspace-id 4d51dd35-0c0b-40b2-8d14-fcb31c67597e --run-id gold_v3_b_150 --dataset-dir evaluation/datasets/marxism_v3 --questions evaluation/datasets/marxism_v3/questions_blind_all.jsonl --top-k 20`
（只补 35 题），之后依次重跑 v3_evaluate_retrieval.py / v3_prepare_c.py / v3_c_judge_v2.py /
v3_c_review_150.py / v3_finalize.py / v3_build_human_calibration.py。
当前指标已覆盖全部可答题，可直接使用；补齐只影响空白题与变体的统计完整性。
