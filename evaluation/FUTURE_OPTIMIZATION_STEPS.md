# RAG 评测：未来优化方向（可执行步骤）

- 更新日期：2026-12-19
- 分支：`codex/rag-evaluation-v2`
- 定位：把 `EVALUATION_ROADMAP.md` 的剩余项转成**按优先级排序、可直接执行**的步骤清单。
  每项含「依据 / 动作 / 验收 / 产物」，落地的判断标准沿用路线图执行纪律。
- 已完成的事实基线见文末「已确认结论」，避免重复已证伪的方向。

---

## P2 续作（分支 `codex/rag-optimization-p2`，2026-12-18 起）

> 本节是 P1 清单完成后的续作计划（步骤 0 全零 API 已落地）。总报告：`results/opt_p2_delivered/STEP0_REPORT.md`。

| 步骤 | 方向 | 外部依赖 | 状态 |
|---|---|---|---|
| 0.1 | 送达上下文口径评测（delivered FER/soft，复现 `build_llm_context`） | 无 | ✅ 完成 |
| 0.2 | MRR@20 计算 bug 修正 + v3 重算 | 无 | ✅ 完成 |
| 0.3 | gold 缺陷独立修正（`gold_v3_corrections.json`） | 无 | ✅ 完成 |
| 1 | 生产上下文生成 A/B（SYSTEM_PROMPT 773872df × 预算 12000 vs 32000） | deepseek 付费（先 dev 38 题，通过后全量 150） | ✅ 初筛通过（max_tokens=2000）；全量 150 按成本考量跳过（用户 2026-12-19 决策，不再复核）；生产参数已落地（max_tokens=2000、CONTEXT_MAX_CHARS=32000） |
| 2 | PRF 扩展消融（去掉碎片化 PRF query，零 API 固定锚点检索 A/B） | 无 | ✅ 完成；`QUERY_PRF_ENABLED=false` 已落地 |
| 3 | 当前生产全部改动 vs 冻结 v3 B 的整体前后答案质量（1 臂 150 题） | deepseek 付费（已完成 150/150） | ✅ 完成；报告 `results/opt_p2_prod_after/PROD_AFTER_REPORT.md` |
| 4 | 可选：top20 父块去重 / 样本扩到 300+ / 第二份人工评分 | — | 按需 |

### 步骤 0 结果摘要（已完成，零 API）

- **0.1 delivered FER/soft**（`scripts/opt_p2_delivered_metrics.py` → `results/opt_p2_delivered/DELIVERED_METRICS.md`）：
  镜像重建与真实 `build_llm_context` 逐块一致 150/150、重建 `context_info` 与冻结输出 150/150 一致、top20 父块参考值与已发布 `parent_unit` 指标一致（0.3867/0.6800）。
  **生产 `CONTEXT_MAX_CHARS=12000` 下 core75 实际送达只有 delivered FER 0.2533 / soft 0.5111**（parent_unit 0.3867/0.6800 是"top20 父块全送达"的上界）；预算 32000 时回到 0.3867/0.6800。
  核心 75 题 required 父块单元 186 个：完整送达 85（45.7%）、在 top20 内但被 12000 预算丢弃 34（18.3%）、top20 没进 67（36.0%）。
  35 条 badcase 中 15 条有被预算丢弃的 required 单元（m002/m003/m004/m006/m008/m011/m016/m034/m036/m043/m049/s010/s018/var-002/var-008）。
- **0.2 MRR 修正**（`evaluate_b_retrieval.py` `ranked[:10]`→`ranked[:k]`；`scripts/opt_p2_mrr_recheck.py` → `mrr_recheck.json`）：
  v3 `mrr_at_20` 0.398→**0.4054**（`mrr_at_10` 仍 0.398；FER/Hit/nDCG 不变）；v1/v2 归档文件未动（修正值 v1 0.7999 / v2 0.1738）；`opt_p0_k_sweep` 里 `mrr_at_20` 同受此 bug 影响（实为 MRR@10），不影响 FER 结论。
- **0.3 gold 修正**（`datasets/marxism_v3/gold_v3_corrections.json`，冻结 `gold_v3.jsonl` 未动，sha256 校验一致）：
  修正 s004/s008 两题元指令式 gold（原 gold 为"需逐条列出/需要结合…说明"，无实质要点；s004 还缺 required 证据 `paper_01:6`）；
  审计注记 n015 空白判定边界、m026/m033 单薄 gold、m048 泛化 gold。
  注：s004/s008 的 B 输出在 @12000 已收到完整证据父块，但答案仍漏点（s004 只覆盖 1/3），属生成侧未用好证据。

### 步骤 1 方案与执行进展（初筛通过；全量按成本跳过；生产参数已落地）

1. 复用冻结检索结果（`rag_outputs.jsonl` 的 `retrieved` + `query_plan.standalone_query`），**用真实 `build_llm_context` 构造送模上下文**（修复 `opt_p1_grounded_realb.py` 用 top20 子块拼 13.6k 文本、与生产 12k 父块上下文不一致的问题）。
2. 提示词用生产 `app.llm.SYSTEM_PROMPT`（hash `773872df`）；`run_b_eval.py` 已加 `--system-prompt eval|prod`。
3. 双臂：A = `CONTEXT_MAX_CHARS=12000`（生产现状）；B = `CONTEXT_MAX_CHARS=32000`（父块全送达）。
4. 先 dev 38 题初筛（含 10 道空白题），验收：core 正确率升、跨文档正确率升、空白拒答 ≥0.98、单文档不回退；通过后全量 150 题。

**执行进展（2026-12-18，脚本 `scripts/opt_p2_prod_context_{ab,blind,judge,summary}.py`，报告 `results/opt_p2_prod_context/SCREEN_REPORT.md`）**：

- **关键发现：生产 `app/llm.py` 硬编码 `max_tokens=900` 截断答案**。同 payload 裸测 s001：900→`finish_reason=length`（900 tokens，句中截断），2000→`stop`（1246 tokens，完整）。在 2000 上限下 A/B 两臂仍有 31/48、33/48 题 completion_tokens>900，即生产上限会截断约 2/3 答案；`_post_chat_payload` 忽略 `finish_reason`。
- **初筛 1（max_tokens=900，协议被截断污染，作废）**：A strict 0.6316 / cov 0.8531，B 0.6053 / 0.8816，验收未过（B 上下文更长→答案更长→截断更重）。可答题句末无终止符 A 29/38、B 33/38。
- **初筛 2（max_tokens=2000，唯一协议修正，验收通过）**：
  - 总体 strict：A 0.7105 → B **0.8158**（+10.53pt）；mean coverage：0.8882 → **0.9364**（+4.82pt）
  - 多跳 strict：0.68 → **0.80**；单文档 strict：0.7692 → **0.8462**；空白拒答双臂 10/10
  - 配对：B 独对 5 题（s003/s023/m021/m047/m049），A 独对 1 题（s001）
  - 仅提高 max_tokens（同 12000 预算）：strict +7.89pt；32000 预算下：+21.05pt（截断掩盖收益）
  - 残余截断：finish=length A 3/48（m003/m007/m021）、B 6/48（m005/m007/m009/s011/m021/m029）
- **全量 150 题（`full_mt2000/`，max_tokens=2000）：按成本考量跳过（用户 2026-12-19 决策，不做复核）**。此前 A 臂完成 71/150（answerable 51 + blank 20）后 DeepSeek 返回 402 Insufficient Balance、B 臂 0/150，已生成部分仅留档、不做 A/B 对比；结论以 dev 初筛（38 可答 + 10 空白）为准，局限见 `SCREEN_REPORT.md`。
- **生产参数已落地（2026-12-19，用户确认免全量复核直接改）**：
  - `app/llm.py` `generate_with_llm`/`stream_with_llm`：`max_tokens` 900→**2000**；
  - `CONTEXT_MAX_CHARS` 12000→**32000**（`.env` + `app/config.py` 默认值 + `.env.example`/`.env.production.example` + `docs/RAG_OPTIMIZATION_SUMMARY.md`）；
  - `QUERY_PRF_ENABLED` true→**false**（同上）；
  - 验证：`effective_settings` 读出 context_max_chars=32000、query_prf_enabled=False；`generate_with_llm` payload max_tokens=2000、temperature=0.1。
  - 未做：`finish_reason=="length"` 可观测/告警（仍为后续可选改进；2000 上限下 dev 残余截断 A 3/48、B 6/48）。

### 步骤 2 结果摘要（✅ 完成，零 API，报告 `results/opt_p2_prf_ablation/PRF_REPORT.md`）

- `app/retrieval.build_prf_query` 产生的第 3 条扩展 query 混入 PDF 字间空格碎片词（如 `... 思看 家与 系时 与市 尔看 导致`），且生产 `QUERY_PRF_ENABLED=true` 从未消融。
- 固定锚点（冻结 `query_plan`，本地 BGE+BM25+RRF 重放，`prod_prf` 重放与冻结 top20 exact set 75/75、PRF 复算 75/75 一致），只去掉 PRF query 重跑：
  - parent_unit FER@20（主指标）：0.3867 → **0.4267**（+4.00pt，得 m015/m033/m034/s003，失 m043）；strict FER@20：0.2533 → **0.2800**（+2.67pt）
  - 排序类基本不变/微降：Hit 0.8667→0.8533、nDCG 0.3711→0.3710、MRR 0.4054→0.3983
  - delivered FER@12000：0.2533→0.2667（+1.33pt，新增命中多在 top20 尾部被预算截掉：丢弃 required 单元 34→39）；delivered@32000：0.3867→0.4000
- 结论与落地：`QUERY_PRF_ENABLED=false` 零成本提升主指标，与预算扩容叠加；**2026-12-19 已落地**（`.env` 及 `app/config.py` 默认值 `False`）。

### 步骤 3 结果摘要（✅ 完成，报告 `results/opt_p2_prod_after/PROD_AFTER_REPORT.md`）

- **口径**：产品级前后对比，多变量合并（生产提示词 773872df + max_tokens 2000 + 预算 32000 + PRF 关）
  vs 冻结 v3 B（评测提示词 0cd7aac8 + temp0 + mt900 + 预算 12000 + PRF 开），**不做单变量归因**。
- after 臂检索用冻结 `query_plan` 去 PRF 本地重放（零 API），保真 exact set 150/150、PRF 复算 150/150；
  150 次 deepseek 调用 0 错误（stop 136 / length 14）。
- **同协议 rubric_v3 逐要点盲判（R1/R2 随机隐藏）**：
  核心严格正确率 **0.4267→0.7467（+32.0pt，CI 不重叠）**、覆盖率 0.7544→0.9100；
  多跳 0.38→0.72、单文档 0.52→0.80、变体 0.32→0.64、全部可答题 0.40→0.72；空白拒答 1.00→1.00。
  配对：after 独对 34 题、before 独对 2 题；**6 项验收全通过**。
- **口径注意**：before 为同协议重判值（核心 0.4267），与已发布 v3 语义判定（核心 0.64 / 变体 0.72）协议不同；
  前后净效应以同协议 before/after 为准，已发布数字仅作参考锚点，勿直接相减。
- 14 题在 mt2000 仍截断（10 判 correct / 4 partially），"length" 告警仍未落地，为残余风险。

---

## 优先级总览

| 优先级 | 方向 | 外部依赖 | 预期收益 | 建议顺序 |
|---|---|---|---|---|
| P1-4 | 答案质量优化（grounded 提示词 A/B） | 无（冻结 dev 集，可零 API 或复用 B 输出） | 高（跨文档题是最大短板） | **先做** |
| P1-3b | rerank 三臂严格 A/B（可选） | 需 GPU + 权重（已备好） | 中（约 +8pt，未分离扩池效应） | 有余力再做 |
| P2-7 | 扩大样本到 300+ | 需 B 重跑 deepseek（付费） | 中（收窄 CI，发布级结论） | 发布前做 |
| P2-5 | 第二份独立人工评分 | 需真人评审 | 低（统计严谨性） | 按需 |
| P2-6 | 跨语言评测 | 需建英文题库 + B 重跑 | 低（扩展维度） | 最后 |

**核心判断**：检索侧的调参空间已被两轮实验基本证伪（加 K、词面重排、多跳分解、清洗、按小标题切块、
rerank@pool20 均无 FER 收益）。下一步收益主要在**答案生成侧**与**评测口径严格化**，不在检索排序。

---

## 步骤 1（P1-4，优先做）：答案质量针对性优化

> **进度（2026-12-18）：✅ 已落地生产，全部完成。**
> 初筛 `GROUNDED_AB_REPORT.md`：跨文档严格正确率 0.30→0.60、覆盖率 0.725→0.817。
> 真实复核 `real_b/REAL_B_REPORT.md`（deepseek 重跑 12+10 题，0 错误）：跨文档 0.20→0.60（+40pt）、
> 覆盖率 0.675→0.817、2 道误拒答改为有据部分作答、单文档不回退、空白拒答 10/10=1.00，5 项验收全通过。
> **已落地**：用户确认后修改 `app/llm.py` SYSTEM_PROMPT——新增规则5（逐条覆盖）、改写规则6（部分作答，仅完全无关才拒答），
> 原规则6–10 顺延为7–11，注入防护/引用/排版全部保留；hash `ba166cdd`→`773872df`。
> 回归脚本 `verify_prompt_landing.py`：静态规则 + 真实 deepseek 行为（误拒答修复、空白仍拒答、排版不回退）全部 PASS。

### 依据
- v3 答案质量：核心可答题 0.64、空白拒答 0.98、口语变体 0.72。
- 最大短板是**跨文档题 45/72 正确**，错误归因首位「要点覆盖不完整」30 题；
  另有 4 题可答题误拒答、1 题空白无据作答。
- 检索侧已证「证据基本送达」（parent FER 0.3867，文档级理想 top100 29/30），
  说明缺口在「LLM 是否用好了送达的证据」，属生成侧问题。

### 动作
1. 冻结 dev 集（不碰 test / adversarial），抽出跨文档题与误拒答题组成 dev-A/B 对照集。
2. 只改 grounded 提示词，设计两版：
   - **A（现状）**：严格要求全部证据支撑才作答，否则拒答。
   - **B（候选）**：允许「部分覆盖时给出有据的部分答案并标注覆盖不足」，空白题仍强制 abstention。
3. 复用冻结的 B 检索输出与证据，只重跑生成段（若需新生成则记 API 成本）；或会话内智能体模拟生成做零 API 初筛。
4. 用 `scoring_rubric_v3.md`（覆盖率边界 ≥0.85 correct / 0.5–0.85 partial / <0.5 incorrect）逐题判定。

### 验收
- 跨文档题正确率显著高于 baseline；
- 空白题拒答率不下降（仍 ≥0.98）——这是硬约束，防止「部分作答」规则误伤空白题；
- 单文档题不回退。

### 产物
`evaluation/results/opt_p1_grounded_ab/`（提示词版本、逐题判定、分组指标、报告）。

---

## 步骤 2（P1-3b，可选）：rerank 三臂严格 A/B — ✅ 完成，结论：不启用（已回滚）

> **最终结论（2026-12-18 晚，全量实测定案）**：rerank **生产默认关闭**（backend=none, candidates=20）。
> 过程：headroom 子集三臂显示纯 rerank +0.1818（条件口径），据此曾设为默认；但**全量 75 题实测证伪**：
> pool100 仅 +1.33pt parent FER@20（0.3867→0.4000，救回4/回退3）且延迟 +24s/题、单文档回退；
> pool50 折中零增益（0.3867→0.3867）。用户决定回滚到关闭，已执行并验证。
> **教训**：条件子集折算（+8pt）不可外推为全量决策依据，必须全量实测。
> 详见 `results/opt_p1_rerank/RERANK_DECISION.md`（顶部最终状态）、`FULL_COMPARE_REPORT.md`、`POOL50_REPORT.md`。

### 依据
- 本轮已解除权重阻塞（modelscope 下载 bge-reranker-base，SHA 校验通过，`.model_cache/` 不进 git）。
- pool=20 干净 A/B：parent FER 不变、nDCG +0.044 → 当前配置下 rerank 只改顺序、不改召回集。
- 放大池分析：pool=100 理论上界 0.8133、33/75 题有空间，真实 cross-encoder 救回 6/33 题，
  折算全集约 +8pt（0.3733→0.4533）——但扩池效应与 rerank 效应**未分离**。

### 动作
1. 前置：上 GPU（否则 pool=100 打分 CPU 需数十分钟），权重已在 `.model_cache/`。
2. 做**三臂**严格对照（候选池均来自同一冻结 query_plan 检索）：
   - 臂1：pool=20，无 rerank（现状基线）；
   - 臂2：pool=100，**无** rerank，仍截 top20（分离纯扩池效应）；
   - 臂3：pool=100 + cross-encoder rerank，截 top20（扩池 + rerank）。
3. 比较臂2 vs 臂1（纯扩池增益）、臂3 vs 臂2（纯 rerank 增益）——现有 +8pt 是两者之和。

### 验收
- 臂3 相对臂2 在 parent_unit FER@20 上有独立、显著增益，且单文档题不回退；
- 记录 GPU 下的 p50/p95 延迟与吞吐，确认生产可接受。

### 产物
`evaluation/results/opt_p1_rerank/` 下新增 `three_arm.json`；更新 `RERANK_DECISION.md`。
复现脚本已备：`opt_p1_rerank_pool_sweep.py`（批量版，GPU 下可跑完）。

---

## 步骤 3（P2-7，发布前）：扩大样本到正式规模

### 依据
- v3 为 150 题（核心 n=75），正确率 CI 0.527–0.739，较宽，不宜作系统级发布结论。

### 动作
1. 按 v3 同一出题规则（自然问句、概括/对比、依据小标题、重点跨文档）扩到 300+ 题。
2. 重点补**跨文档题型**；`source_seed_id` 严格配对变体。
3. B 重跑需 deepseek（付费）——先探测余额，按 cache 断点续跑。
4. A/C 继续零 API（会话内智能体），沿用冻结 rubric。

### 验收
- 核心题 CI 收窄到 ±0.05 以内再发布系统级结论；
- 冻结哈希、分集、变体配对全部校验通过。

### 产物
新题库 `marxism_v3_full/`、B 输出、下游评测报告；`STATUS.md` 增段。

---

## 步骤 4（P2-5，按需）：第二份独立人工评分

### 依据
- 当前校准是单人；QWK 因单人 + 分数压缩失真，已改用稳健指标（判定一致 0.8、空白 1.0、相邻 0.8315）判定通过。

### 动作
1. 再收 1 名评审对同一 20 题评分（盲评表已备 `calibration_blind_form_v3.html`）。
2. 用 `v3_compute_agreement.py` 算评审间 QWK / ICC。

### 验收
- QWK 或 ICC ≥ 0.7 才算统计上站得住；否则坐实是 rubric/分布问题而非检索问题。

### 产物
`inter_rater_agreement_v3.json` 增评审间字段。

---

## 步骤 5（P2-6，最后）：跨语言评测

### 依据
- 第二轮排除了 2 篇英文 PDF，跨语言对照延后（v2 附录 A）。

### 动作
1. 单独建英文 / 中英混合题库（沿用概括/对比口径）。
2. 测跨语言检索（中文 query 检索英文文档、英文 query 检索中文文档）与 grounding。

### 验收
- 与 v3 同口径对照，量化语言对 parent FER 与答案质量的影响。

### 产物
跨语言题库与对照报告。

---

## 已确认结论（不要再重复的方向）

| 方向 | 结论 | 证据 |
|---|---|---|
| 扩大 K / 候选池（不改 rerank） | 证伪，FER@20 仅 +1.3pt | P0 k_sweep |
| 词面重合度重排代理 | 证伪，语义场景反降 | P0 rerank_proxy |
| 多跳查询分解 | 收益有限（+2pt，上界 +6pt） | P0 multihop_decompose |
| 字间空格清洗 | 证伪，仅 0.21% 字符受影响 | P1 chunk_clean |
| 按小标题切块 | 证伪，覆盖反降 | P1 fixed_evidence_ab |
| rerank @ pool=20（当前配置） | FER 零变化，仅 nDCG +0.044 | P1 rerank_ab |
| 检索判不相关的「硬失败」 | 不存在；缺口是融合/截断，文档级 top100 可召回 29/30 | P0-2 doc_miss |

**主指标口径固定**：parent_unit FER@20（辅以 strict）；答案质量用 core 正确率；跨轮只用同口径。
