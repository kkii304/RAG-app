# 第二轮 C 阶段交接（D 阶段人工校准用）

生成时间：2026-12-16 ｜ 结果目录：`evaluation/results/c_in_session_judge_v2/`

## 1. 本轮评分方法（与 v1 不同，务必注意）

- **A / C 由会话内评测智能体执行，零外部 API**；B 是唯一调用 `deepseek-chat` 的阶段。
- v1 的 C 是"会话内逐题人工式语义打分"；**v2 的 C 是评测智能体制定的确定性 rubric 映射**
  （依据答案对必需要点的证据覆盖、是否误拒、引用有效性与篇幅），由
  `evaluation/scripts/v2_c_judge.py` 执行，并经过抽样复核修正了两轮规则缺陷。
- 因此 **v1 与 v2 的答案质量绝对分不可直接比较**。干净的跨轮对照是程序计算的检索指标
  （FullEvidenceRecall@20 / Hit@20 / nDCG@20），见 `comparison.json`。
- 严格字面覆盖口径可能低估"语义等价但措辞不同"的回答——这正是阶段 12 人工校准
  （QWK/ICC）要检验的评分器可靠性。

## 2. 盲评隔离

盲评包 `blind_packets_*.jsonl` 只保留评分所需字段，剥离了 `model`、`query_plan`、
`latency_ms`、生成 prompt、温度、检索配置名、配置哈希、版本标签、`baseline/optimized` 等
B 身份信息。`handoff_validation.json` 的 `all_pass=true`。第一轮冻结文件与哈希全部未改动。

## 3. 结果概览

| 项 | 数值 |
|---|---|
| 核心题严格正确率 | 0.1583（95% CI 0.1176–0.2099） |
| 单 chunk / 多 chunk | 0.55 / 0.0278 |
| dev / test | 见 `judge_summary.json` |
| 空白题正确拒答率 | 1.0（0 幻觉） |
| 变体可答题正确率 | 见 `judge_summary.json` |
| 变体配对退化率 | +0.05（20 对，bootstrap CI 见 summary） |
| FullEvidenceRecall@20 | 0.3417（v1 为 0.9042） |

主要失败归因：可答题误拒 91、召回/排序失败 80、上下文覆盖不足 49（`error_taxonomy.csv`）。

## 4. D 阶段人工校准（真人完成，禁止由编排方代打分）

1. **推荐入口（20 题精简版）**：`human_calibration/calibration_blind_form_20.html`。
   从 116 题校准样本按分层配额抽取 20 题（R01–R20 重编号随机排序），覆盖全部题型分层、
   dev/test/adversarial 与可答/空白两类；隐藏 B 身份、C 判定与分数、分层标签。
   抽样依据见 `calibration_20_selection.md`（编排方文件，评审员勿看）。
2. 完整版备用：`human_calibration/calibration_blind_form.html`（116 题，R01–R116）。
   两套表单的编号互不通用，评分键与导出文件也分开，不要混用。
3. 评审员填评审编号后逐题评分；可答题打六维 1–5 分并选判定，空白题只选拒答类型。
   `calibration_key.json` / `calibration_key_20.json` 是序号→题目 ID / 分层 / C 判定的映射，**评审员不要打开**。
   建议两名评审独立评同一套 20 题，以便同时算评审间一致性与各评审 vs C 的偏差。
4. 回收 JSON 放入 `human_calibration/` 后运行：
   - 20 题版：`python evaluation/scripts/v2_compute_agreement.py --set 20`（读 `human_calibration_20_<rater>.json`，产出 `inter_rater_agreement_20.json`）
   - 完整版：`python evaluation/scripts/v2_compute_agreement.py`（读 `human_calibration_<rater>.json`，产出 `inter_rater_agreement.json`）
   产出 QWK、完全一致率、相邻一致率、空白题判定一致率；<0.6 需修订 rubric 重评，验收建议 ≥0.7。

## 5. 已知限制

- C 是盲评、不是人工金标准；发布判断以阶段 12 人工校准为准。
- 10 篇中文论文中 8 篇 PDF 文本层含字间空格，导致分词退化为单字+零散 bigram，
  且 B 送给模型的 evidence 带空格换行。这是**语料属性**，不是检索配置变化；
  归因时不可把由此造成的低分误记为"题目变难"的净效果。
- 所有题的 `allowed_document_ids` 均为全部 10 篇（同语料全干扰设计），
  不存在 dev/test 语料隔离，因此无证据泄漏风险。
- 本轮不纳入英文文献；跨语言对照实验延后至 `ROUND2_PLAN.md` 附录 A。
- 优化实验（rerank / 扩大候选池 / 自适应 top_k / 上下文压缩）应另开独立目录，
  不碰本轮与第一轮的冻结结果。
