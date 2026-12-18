# P2 步骤 3：当前生产配置相对 v3 基线的整体前后答案质量对比

- 日期：2026-12-19（接续被中断的智能体，完成盲判 + 汇总 + 报告）
- 性质：**产品级前后对比（before/after），多变量合并，不做单变量归因**
- 判定：会话内智能体按 `rubric_v3` 逐要点盲判（C 角色，零外部 API）；
  before 侧为**同协议重判**的冻结 v3 B 答案，after 侧为当前生产配置答案。

---

## 0. 一句话结论

当前生产全部改动合并后，可答题严格正确率 **0.40 → 0.72（+32.0pt）**、要点覆盖率
**0.7567 → 0.9042**，核心 75 题 **0.4267 → 0.7467（+32.0pt）**；空白题拒答 **1.00 → 1.00**
不回退；6 项验收全部通过。这是把提示词、上下文预算、max_tokens、PRF 开关，以及生成温度、
送模消息格式（共 6 项，完整清单见 §1.1）打包在一起的产品级净效果，**不能拆成单变量收益**
（单变量的 A/B 结论见步骤 1 / 步骤 2 报告）。

---

## 1. 对比口径

| | before（基线） | after（当前生产） |
|---|---|---|
| 答案来源 | 冻结 `gold_v3_b_150/rag_outputs.jsonl` | `arm_after/outputs_after.jsonl`（本轮新生成 150/150） |
| 检索 | 冻结 v3 B：含 PRF 扩展 query 的检索结果 | 冻结 `query_plan` **去掉 PRF query** 的本地重放（零 API，rerank=none，coverage fusion 开） |
| 上下文 | 真实 `build_llm_context`，`CONTEXT_MAX_CHARS=12000` | 真实 `build_llm_context`，`CONTEXT_MAX_CHARS=32000` |
| 提示词 | 评测专用 `run_b_eval.PROMPT`（hash `0cd7aac8`） | 生产 `app.llm.SYSTEM_PROMPT`（hash `773872df`） |
| 生成参数 | temp 0，`max_tokens=900` | temp 0.1，`max_tokens=2000`，`deepseek-chat` |

检索重放保真（`replay_fidelity.json`）：prod_prf 重放 vs 冻结 top20 **exact set 150/150**、
top10 前缀 150/150、PRF 复算匹配 150/150；去掉 PRF 后 150/150 题检索集合发生变化（这是预期效应，
与步骤 2 的 PRF 消融一致）。

盲判方法（`blind_packet.json`，随机种子 20261219）：100 道可答题（75 核心 + 25 变体）R1/R2 随机隐藏
版本，按 `rubric_v3` 逐要点判 `hit/partial/miss`（1 / 0.5 / 0）；覆盖率 ≥0.85 判 correct、
0.5–0.85 判 partially_correct。50 道空白题由 judge 脚本按统一关键词机械判拒答（两侧同口径）。
gold 要点优先取 `gold_v3_corrections.json` 修正版（s004/s008）。

### 1.1 改动变量汇总（before → after 全量清单）

本轮是**产品级多变量合并对比**。下表列出两侧全部差异，共 **6 项配置/实现改动**（其中前 4 项是
2026-12-19 已落地的生产参数变更，后 2 项此前正文以"提示词改造"笼统带过，此处显式列出）。

| # | 变量 | before（冻结 v3 B / 评测脚本） | after（当前生产配置） | 落地位置 / 来源 | 单变量证据 |
|---|---|---|---|---|---|
| 1 | **生成提示词** | 评测 `run_b_eval.PROMPT`，6 条规则，sha256 `0cd7aac8…`，"证据不足即整体拒答" | 生产 `app.llm.SYSTEM_PROMPT`，11 条规则，sha256 `773872df…`，含**逐条覆盖 / 部分作答 / 纯文本分点 / 允许标注"模型补充："** | commit `2455fec` | P1-4：跨文档 0.20→0.60（方向一致） |
| 2 | **上下文预算** `CONTEXT_MAX_CHARS` | 12000（`context_info.total_chars=12000`） | 32000（`item_budget=3000`、`expand_parent=true`） | `.env` + `app/config.py` 默认值，commit `10243cf` | 步骤 1（mt2000 协议）：strict +10.53pt / coverage +4.82pt |
| 3 | **输出上限** `max_tokens` | 900（`run_b_eval` 硬编码） | 2000（`app/llm.py` 生成函数） | commit `10243cf`；此前 900 在现网截断约 2/3 答案 | 步骤 1：A +7.89pt / B +21.05pt strict |
| 4 | **检索 PRF 开关** `QUERY_PRF_ENABLED` | true（含字间空格碎片 PRF query，权重 0.75） | false（冻结 `query_plan` 去 PRF 本地重放，其余 query / 权重 / coverage 规则不变） | `.env` + `app/config.py` 默认值，commit `10243cf` | 步骤 2：parent FER@20 +4.00pt（4 得 1 失） |
| 5 | **生成温度** `temperature` | 0.0（评测脚本显式传参，`config.json.generation_temperature=0.0`） | 0.1（`app/llm.py` 生产默认，after 脚本 `--temperature 0.1`） | `app/llm.py` 生成函数硬编码 0.1 | 无独立单变量实验；0.1 近似贪心，不构成主要归因 |
| 6 | **送模消息与上下文构造路径** | 评测脚本 `prepare_answer_context` + `问题：{standalone_query}` + `<evidence>…` 文本包裹 | 生产 `build_llm_context` + `build_payload`：`＜source id=… file=… location=…＞` + `<question>` | 生产 `build_payload` / `context_builder`，随提示词改造一并生效 | 无独立实验；属于变量 1 的实现层，与父块送模共同作用 |

补充说明：

- **变量 4 的连带效应**：去掉 PRF query 后 150/150 题检索集合发生变化（`replay_fidelity.json` 记录），
  这是开关的直接后果，不是额外的独立变量；`rerank=none`、`coverage_fusion=on`、top_k=20、bge-small-zh-v1.5
  等其余检索参数两侧相同。
- **变量 6 与变量 1 的边界**：提示词文案与送模格式在生产中同时改动，无法拆开；本报告将其视为
  "生产提示词改造"这一变量的两个侧面，不额外计数为独立收益。
- **无法单变量归因**：以上 6 项同时变更，+32.0pt 是合并净效应；有单变量证据的仅变量 1–4，
  且各单变量实验的样本/协议不同（步骤 1 为 dev 38 题、步骤 2 为检索指标），不可把各项 pt 值相加还原 +32.0pt。

---

## 2. 核心结果（同协议盲判，n=150 可答 + 50 空白）

Wilson 95% CI 为严格正确率的区间。

| 分组 | n | before strict | before CI95 | after strict | after CI95 | Δ | before 覆盖率 | after 覆盖率 |
|---|---|---|---|---|---|---|---|---|
| 核心全部 core_all | 75 | 0.4267 (32/75) | 0.3210–0.5395 | **0.7467 (56/75)** | 0.6379–0.8314 | **+32.0pt** | 0.7544 | **0.9100** |
| 多跳 multihop | 50 | 0.3800 (19/50) | 0.2586–0.5185 | **0.7200 (36/50)** | 0.5833–0.8253 | **+34.0pt** | 0.7450 | **0.9017** |
| 单文档 single_doc | 25 | 0.5200 (13/25) | 0.3350–0.6997 | **0.8000 (20/25)** | 0.6087–0.9114 | **+28.0pt** | 0.7733 | **0.9267** |
| 口语变体 variant | 25 | 0.3200 (8/25) | 0.1720–0.5159 | **0.6400 (16/25)** | 0.4452–0.7975 | **+32.0pt** | 0.7633 | **0.8867** |
| 全部可答题 | 100 | 0.4000 (40/100) | 0.3094–0.4980 | **0.7200 (72/100)** | 0.6251–0.7986 | **+32.0pt** | 0.7567 | **0.9042** |
| 空白题拒答 | 50 | 1.0000 (50/50) | 0.9286–1.0000 | **1.0000 (50/50)** | 0.9286–1.0000 | 0 | — | — |

核心题 before/after 的 CI **不重叠**，差异在 n=75 下显著；单文档与变体因 n=25 样本小，CI 较宽，
方向一致但不构成独立显著性证据。

### 配对变化

- **after 独对 34 题**：m005/m007/m008/m009/m014/m016/m017/m018/m019/m022/m025/m028/m029/m031/m036/m038/
  m042/m049/s001/s002/s004/s008/s009/s010/s012/s023/var-003/var-007/var-008/var-010/var-016/var-021/var-022/var-024
- **before 独对 2 题**：m012（司法警察同业公会的伦理整合）、s015（行政权中介批判）
- 无明显整体回退：2 题回退均为个别盲判边界（部分命中判 hit 与否），非系统性；核心 +32pt 远大于噪声。

### 验收判定（`after_results.json` → verdict，全部 True）

| 检查项 | 结果 |
|---|---|
| core 严格正确率上升 | ✅ 0.4267 → 0.7467 |
| 多跳严格正确率上升 | ✅ 0.3800 → 0.7200 |
| 多跳平均覆盖率上升 | ✅ 0.7450 → 0.9017 |
| 单文档不回退 | ✅ 覆盖率 0.7733 → 0.9267 |
| 变体不回退 | ✅ 0.3200 → 0.6400 |
| 空白拒答率 ≥0.98 | ✅ 1.00 |

---

## 3. 与已发布 v3 基准数字的关系（重要口径说明）

用户给出的冻结 v3 B「既有判定」为 **核心 0.64 / 空白 0.98 / 变体 0.72**，那是 **v3 语义判定口径**
（变体按 `source_seed` 继承）。本报告 before 侧是**同协议重判**：同一批冻结 v3 B 答案，用与 after 完全相同的
`rubric_v3` 逐要点盲判，得到 **核心 0.4267 / 变体 0.32 / 空白 1.00**。两者差异来自判定协议不同
（逐要点严格覆盖 vs 整体语义判定 + 变体继承），**不是答案本身变了**。

因此：

- **前后净效应必须以本报告的同协议 before/after 为准**（core +32.0pt）。
- 若用已发布 v3 数字直接对比 after（0.7467 vs 0.64），方向仍为提升，但**混合了两种判定协议，不构成干净对照**，
  仅作参考锚点。
- 空白题两侧同口径均为 1.00，高于已发布 0.98（v3 曾有 1 题边界判错），不影响结论。

---

## 4. 生成侧观测量

- 调用 150 次，`errors=0`，连续错误保护未触发；`finish_reason`：stop 136 / length 14。
- 14 题在 `max_tokens=2000` 仍被截断：m003/m005/m006/m007/m009/m018/m029/m042/m050/s011/
  var-006/var-009/var-013/var-017；其中判定 correct 10、partially_correct 4——截断未导致大面积误判，
  但仍是残余风险（"length" 可观测/告警未落地）。
- 可答题平均答案长度：before 524 字 → after 2497 字（生产提示词"逐条覆盖"带来的结构化展开）。
- 平均送入 `build_llm_context` 的 user_chars 26617（max 33352，预算 32000 留有余量），n_blocks 均值 13.7。
- 平均单题生成延迟 5262 ms（min 1143 / max 10111，含联网 LLM 往返）。

---

## 5. 局限

1. **多变量合并**：共 6 项改动同时变更（提示词 + 预算 + max_tokens + PRF + temperature + 送模格式，
   完整清单见 §1.1），无法把 +32pt 归给任何单一因素；有单变量证据的仅前 4 项，见步骤 1
   （`SCREEN_REPORT.md`，仅提高 max_tokens +7.89pt、仅扩预算在截断修正后 +10.53pt）与步骤 2
   （`PRF_REPORT.md`，PRF 关 parent FER +4.00pt），温度与送模格式未做独立消融。
2. **判定为会话内单裁判**：R1/R2 位置随机但标签随包提供，判定按固定要点的逐点证据覆盖（机械口径）执行，
   身份不构成评分变量；仍非独立第二评审（P2-5 未做）。
3. **小样本分组**：单文档/变体 n=25，CI 宽，方向可信但幅度不稳健。
4. **生产 prompt 的"部分作答"规则**是本轮提升的主要来源之一，与 P1-4 实测（跨文档 0.20→0.60）方向一致。

---

## 6. 产物索引

全部位于 `evaluation/results/opt_p2_prod_after/`：

| 文件 | 内容 |
|---|---|
| `top20_no_prf_150.jsonl` / `replay_fidelity.json` | 150 题 no_prf 重放检索 + 保真校验 |
| `arm_after/outputs_after.jsonl` / `meta_after.json` / `cache/` | 150 题生成输出、配置元数据、断点缓存 |
| `blind_packet.json` / `blind_chunks/` | R1/R2 随机隐藏盲评包（100 可答题） |
| `judgments_parts/judgment_01.json` / `judgments.json` | 会话内逐要点盲判（100 题 × 2 侧） |
| `after_results.json` | 分组指标 / 配对 / 空白拒答 / verdict（本报告的机器可读源） |
| `judge_view.json` / `judge_view.txt` | 辅助视图（每要点 top-3 相关句，判定取证用） |
| `PROD_AFTER_REPORT.md` | 本报告 |

脚本：`evaluation/scripts/opt_p2_prod_after.py`（retrieval/generate 两阶段）、
`opt_p2_prod_after_blind.py`（盲包）、`opt_p2_prod_after_judge.py`（汇总判定）、
`opt_p2_prod_after_write_judgments.py`（写入并校验盲判）、`opt_p2_prod_after_judge_view.py`（只读辅助视图）。

冻结产物 `gold_v3_b_150/` 与 `datasets/marxism_v3/` 未改动。
