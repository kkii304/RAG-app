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
| 12. 人工校准 | 工具就绪，待真人评分 | 116 题分层样本 + 盲评工作表 + QWK/ICC 脚本 |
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
