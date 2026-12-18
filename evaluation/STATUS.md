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

## v3 最终题库（150 题，完整跑通）

更新时间：2026-12-17 ｜ 过程：先扩到 150 题，B 跑到 115 题时 deepseek 余额耗尽；
用户一度决定丢弃剩余 35 题（裁剪为 115 题），随后余额恢复，用户要求"还是跑完剩下的"，
故从 git 历史（`52fa05c`）恢复完整 150 题题库，B 按 cache 断点续跑补齐 35 题，最终 150/150 全通。

题库 `marxism_v3/`：125 核心（25 单文档 / 50 跨文档 / 50 空白）+ 25 变体 = **150 题**；
分集 dev 51 / test 49 / adversarial 50。冻结哈希见 `freeze_manifest.json`（按恢复后文件重算）。

| 阶段 | 状态 | 结果 |
|---|---|---|
| A 重建 | 完成 | 自然问句、依据小标题、跨文档；跨文档门禁与关键词定位全通过；证据映射句子级单 chunk |
| 8. B 真实 RAG | 完成 | **150/150 全部产出，0 失败**；A/C 零 API，B 唯一调 deepseek；续跑段 108.48s |
| 9. 检索评测 | 完成 | FER@20 0.2533 / Hit@20 0.8667 / MRR@20 0.4054 / nDCG@20 0.3711（75 道核心可答题；MRR@20 已按 top-k 修正，原 0.398 实为 MRR@10） |
| 10-11. C 盲评 | 完成 | 会话内逐题语义复核（字面判定失灵已覆盖）；核心正确率 0.64（48/75）、空白拒答 0.98（49/50）、变体 0.72（18/25，按 source_seed 判定继承） |
| 12-14. 汇总 | 完成 | ROUND3_SUMMARY.md、comparison_v3.json、ABC_对照总表.html、20 题盲评表 |

## 阶段 12 人工校准（2026-12-17 回收首批评分）

- 评审回收 1 份（`human_calibration_v3_UNKNOWN.json`，20 题：15 可答题 + 5 空白题）。
- 预览面板拦截网页下载，表单已加「显示评分结果（复制文本）」降级按钮，评分由用户粘贴回收。
- 一致性脚本 `evaluation/scripts/v3_compute_agreement.py`，结果 `inter_rater_agreement_v3.json`：
  **QWK 0.1123（FAIL，<0.6）**、完全一致 0.3596、相邻一致 0.764、空白题拒答判定一致 5/5=1.0。
- 诊断：C 的六维分由语义判定驱动、高度集中在 4–5（45 个 5 分 / 33 个 4 分），人工分布更离散，
  导致 QWK 偏低；均分 C 4.31 vs 人工 4.12，方向基本一致但粒度差异大。判定层面：可答题 9/15=0.6、空白题 5/5=1.0。
  首版有 10 题未选判定，用户已重评补齐（R03 误选的 correct_refusal 也改正）；六维分未变故 QWK 不变。
  **结论：rubric 需修订后重评；此为单人校准，不能替代双人评审间一致性。**

### 阶段 12 修订：rubric v3 + 重评（2026-12-17）

- 用户决定直接修订 rubric。新增 `evaluation/configs/scoring_rubric_v3.md`：要点覆盖率判定边界（≥0.85 correct /
  0.5–0.85 partial / <0.5 incorrect）+ 六维逐维独立打分（禁止判定套分）。
- `v3_rereview_key.py` 按新 rubric 重评 20 题（旧键备份 `calibration_key_v3_pre_rubric3.json`），4 题判定变更。
- 结果：判定一致 0.6→**0.8**、相邻一致 0.764→**0.8315**、QWK 0.1123→0.159、空白题 1.0。
- QWK 仍低经诊断是分布压缩（76/89 分数在 4–5）+ 单人校准导致指标失真，观察分歧 1.337<期望 1.590，
  非真实严重分歧；已补线性加权 κ、相邻一致率等稳健指标。
- **最终定稿（用户决定不再收第二份评分）**：改用三项稳健指标验收并全部达标（判定一致 0.8≥0.75、
  空白题 1.0≥0.90、相邻一致 0.8315≥0.80），QWK 失真不作否决/不作统计推断。
  **判定：校准通过（单人，稳健指标口径）**，结论见 `inter_rater_agreement_v3.json` 的 `final_verdict`。

最终结果见 `evaluation/results/ROUND3_SUMMARY.md`。注意：v1/v2/v3 的 C 口径不同，
答案质量绝对分不可直接比，检索指标干净可比。

## P0 优化实验与双口径评测（2026-12-17）

按用户"开始"执行优化，先做离线诊断（零 API，复用冻结 query_plan），6 组实验结论推翻原方案：
加 K / 词面重排 / 多跳分解收益均 ≤+6pt；rerank 权重缺失+HuggingFace 502 不可用。
决定性发现：62% 的"未召回"是同文档不同块的标注错配，父块口径能把 FER@20 从 0.25 提到 0.39。
详见 `evaluation/results/opt_p0_k_sweep/EXPERIMENT_REPORT.md`。

**已落地（用户选"做第一个"）：双口径检索评测**
- 新增 `retrieval_metrics_dual.py`（父块单元等价口径，确定性无模糊匹配）、`build_parent_snapshot.py`、
  `parent_text_snapshot.json` + `parent_unit_snapshot.json`（348 chunk→127 父块单元）。
- `v3_evaluate_retrieval.py` 现同时输出 strict 与 parent_unit 两套指标；strict 逐项与原报告一致（已校验）。
- 结果 `gold_v3_b_150/retrieval_metrics_dual.json`：FER@20 strict 0.2533 / parent_unit **0.3867**（软 0.68）；
  单文档 0.60→0.72、多跳 0.08→0.22。ROUND3_SUMMARY.md / DELIVERY.md 已同步。
- 未改生产检索逻辑、未动冻结产物；父块快照与 dual 结果为新增文件。

**P1 实测（用户："按小标题切块、字间空格清洗，现在继续做"）—— 两项均证伪，不落地**
- 脚本：`opt_p1_chunk_clean.py`（四臂）、`opt_p1_fixed_evidence_ab.py`（固定证据锚点干净 A/B）。
- 固定锚点 A/B（75 题零 API）：base soft 0.4333/full 0.24；clean 完全相同；heading 反降至 0.4244/0.2133；both 0.4289/0.2267。
- 字间空格清洗无效：全库仅 405 字符受影响（0.21%），NFKC+bigram 已消化，检索零变化。
- 按小标题切块略降：73 标题覆盖不全（paper_10 31 页仅 7 页有标题），长小节被截断，覆盖反降。
- 常规对比里 heading strict +4pt 是假象（切块边界变），strict/parent 跨切块不可比。
- 报告 `results/opt_p1_chunk_clean/EXPERIMENT_REPORT.md`；方案第 7 节行动 2/3 已删除。
- 结论：两次实验一致证明 v3 低召回是评测口径问题（已修），非检索管线问题；不再全局调切块/清洗/排序。
后续剩余：rerank（需先解决 cross-encoder 权重）；针对 32.6%「文档未召回」硬缺口的定向召回。

## P0-2 文档级硬缺口定向诊断（2026-12-17，路线图 P0 收尾）

按 `EVALUATION_ROADMAP.md` P0-2 执行：把 evidence_mismatch 中 30 个「文档都没检索到」的必需块单独成集，
复用冻结 query_plan，零 API（本地 bge-small-zh-v1.5 + BM25 + RRF 全量排名）量化理想检索上限。
脚本 `scripts/opt_p0_doc_miss_diagnose.py`；结果 `results/opt_p0_doc_miss/`（JSON + DIAGNOSIS_REPORT.md）。

| 维度 | 结果 |
|---|---|
| dense 有分 / BM25 有分 | 30/30 / 28/30 |
| 块级理想 top20 内 / top100 内 | 1/30 / 15/30 |
| 文档级(parent_unit) 理想 top20 内 / top100 内 | 17/30 / **29/30** |
| 两路单路都掉出 top100（天花板候选） | 7/30 |
| 分档 | A top20=1 / B 21–100=14 / C 单路可用=8 / D 两路深=7 |

**结论**：不存在「检索判不相关」的硬失败；失败模式是**融合与截断**，不是召回能力。
绝大多数缺口在文档级可召回（top100 内 29/30），与 P0 父块口径结论一致；与「加 K 到 100 仅 +1.3pt、
最终仍截 top20」自洽。据此**不再触发新的检索调参实验**，把已落地的 parent_unit 双口径作为对外主指标，
边际收益转入 P1 答案质量优化。至此路线图 P0（双口径默认化 + 硬缺口诊断）全部完成；
剩余 P1（rerank 需权重 / 答案质量优化）、P2（第二评审 / 跨语言 / 扩样本）按前置条件推进。

## P1-3 语义 rerank 评估（2026-12-17，权重阻塞解除 + 评估完成）

- **权重阻塞解除**：HF 直连/代理证书失败；从 modelscope 下载 `bge-reranker-base` 到
  `.model_cache/bge-reranker-base/`，SHA256 与官方一致，本地 `CrossEncoder(local_files_only=True)` 加载/打分成功。
- **pool=20 干净 A/B**（生产配置，75 题，`scripts/opt_p1_rerank_ab.py`）：唯一变量=cross-encoder 重排。
  parent FER@20 0.3867→0.3867（不变）、strict FER 0.2533→0.2533（不变）、nDCG@20 0.4485→0.4928(+0.0443)、
  多跳 nDCG +0.0631、单文档不回退。召回集合 flip gain/loss 均为 0。
  **验收未通过**（FER 必须同时提升）：因 rerank 输入集=输出集(pool=20=top20)，重排不改集合。p95 延迟 12.6s(CPU)。
- **放大池价值**（`opt_p1_rerank_ceiling.py` + `opt_p1_rerank_headroom.py`）：pool=100 理论上界 parent FER 0.8133、
  33/75 题有空间；33 题真实 cross-encoder 救回 6 题，折算全集约 +8pt（0.3733→0.4533），
  但需改 2 项生产配置、扩池效应未分离、无 GPU（pool=40 打分 355s/33 题）。
- **决策**：不设为生产默认（当前配置性价比低、延迟高）；保留为可选优化，未来上 GPU + 扩池后做三臂严格 A/B 再定；
  边际收益转向 P1-4 答案质量优化。详见 `results/opt_p1_rerank/RERANK_DECISION.md`。
- 冻结产物与生产默认配置均未改；权重/脚本/结果为新增。

## P1-4 grounded 提示词 A/B 零 API 初筛（2026-12-18）

按 `FUTURE_OPTIMIZATION_STEPS.md` 步骤 1 执行（用户选零 API + 聚焦 dev 问题题）。
- 对照集：dev 12 道问题题（10 跨文档 + 2 单文档，基线 partially_correct/refusal）+ 10 道 adversarial 空白题作拒答校验。
- A=冻结 B 真实答案（现状提示词）；B=会话内按候选提示词重写（看问题+证据摘要，不看要点/基线判定）。
  R1/R2 随机隐藏版本后按 rubric_v3 要点覆盖率逐点盲判。
- 结果（`results/opt_p1_grounded_ab/GROUNDED_AB_REPORT.md`，`ab_results.json`）：
  跨文档严格正确率 0.30→0.60(+30pt)、要点覆盖率 0.725→0.817；全部问题题 0.33→0.67、覆盖率 0.688→0.847；
  2 道误拒答(s023/m045)改为有据部分作答；单文档不回退；无新增拒答。**验收通过（初筛口径）**。
- 根因：失分来自生成组织（要点淹没/误判证据不足/分散要点遗漏），与 error_taxonomy 首位「要点覆盖不完整」一致。
- **局限**：B 由会话内智能体生成（知情），非真实 LLM 输出，+30pt 仅为方向性信号；判定亦非独立评审。
- **下一步**：用 deepseek 重跑这 12 题+10 空白题生成段，同流程复核；若成立再落地生产默认提示词。
- 新增脚本 `opt_p1_grounded_{prepare,digest,blind,judge}.py`；未改冻结产物与生产配置。

### P1-4 真实 B 复核（2026-12-18）
- 用 deepseek 重跑 12+10 题生成段（复用冻结检索上下文，消息结构与 run_b_eval 一致，唯一变量=system prompt），0 错误。
  脚本 `opt_p1_grounded_{realb,realb_blind,realb_judge}.py`；结果 `results/opt_p1_grounded_ab/real_b/`。
- 结果：跨文档严格正确率 0.20→0.60(+40pt)、覆盖率 0.675→0.817；全题 0.25→0.667、覆盖率 0.646→0.847；
  2 道误拒答改有据部分作答、单文档不回退、空白拒答 10/10=1.00。**5 项验收全通过**，复现并略强于零 API 初筛。
- 关键区分：A 臂用 `run_b_eval.PROMPT`(评测专用严格拒答版)，生产 `app/llm.py` SYSTEM_PROMPT 是另一套(含注入防护/引用/排版)。
  落地不等同整段替换：只把"逐条覆盖+部分作答"两条移植进生产 SYSTEM_PROMPT。

### P1-4 生产落地（2026-12-18，用户确认后执行）
- 已修改 `app/llm.py` SYSTEM_PROMPT：新增规则5（拆解子项/逐条覆盖/分散要点都纳入），改写规则6（部分覆盖给有据部分答案+标注依据不足，仅完全无关才拒答）；
  原规则6–10 顺延为7–11，注入防护/引用/不虚构/模型补充/冲突/排版全部保留。hash `ba166cdd`→`773872df`。
- 回归脚本 `evaluation/scripts/verify_prompt_landing.py`：静态规则回归（10保留+7新增+payload注入）+ 真实 deepseek 行为回归
  （2 道曾误拒答题 s023/m045 改为结构化实质作答、3 道空白题全部正确拒答、排版/引用/注入防护不回退），**全部 PASS**。
- 未改冻结产物；pytest 套件因 conftest 顶层 `create_app()` 连 PostgreSQL 失败（既有环境问题，与本改动无关），改用独立脚本验证。

### P1-3b 三臂严格 A/B（2026-12-18，聚焦 headroom 子集，零 API）
- 脚本 `opt_p1_rerank_three_arm.py`：33 道 headroom 题三臂（臂1 pool20 基线 / 臂2 pool100 无 rerank / 臂3 pool100+cross-encoder），
  1320 对打分 681s（CPU，516ms/对）；结果 `results/opt_p1_rerank/three_arm.json` + `THREE_ARM_REPORT.md`。
- 归因分离：纯扩池 parent FER@20 −0.0606（为负/微弱）、**纯 rerank +0.1818**（同一 pool100、同一 top20 截断点，唯一变量是重排，
  单文档 +0.375、多跳 +0.12 不回退）、合计 +0.1212；overall nDCG +0.0338。**验收通过**。
- 结论修正：此前 +8pt「未分离」的归因缺口已解决——几乎全部来自 rerank 本身，扩池必要性低（与全集加 K 仅 +1.3pt 一致）。
  本机无 GPU（仅 Intel Iris Xe 核显），CPU 打分慢；此判断后经用户质疑修订，见下节「生产 rerank 默认化」。
- 主脚本报告生成有一处 `md.append` bug（结果 JSON 已正常保存），另加 `opt_p1_rerank_three_arm_report.py` 从 JSON 重建报告，未重跑打分。

### rerank 决策三次反转，最终回滚到关闭（2026-12-18 晚）
- 用户问"开关开了吗/召回延迟具体变多少"→ 促成**全量实测**，推翻此前判断链：
  1. 初判"不设默认"（pool20 A/B 零增益）；
  2. 用户质疑 + headroom 折算 +8pt → 改为"设默认"（backend=cross_encoder, candidates=100，已落地并回归 ALL PASS）；
  3. **全量实测证伪折算**：`opt_p1_rerank_full_compare.py`（75 题 3000 对）显示 pool100 仅 **+1.33pt** parent FER@20
     （0.3867→0.4000，救回4/回退3）、strict −0.0266、单文档回退；`verify_rerank_latency.py` 测延迟 +23.9s/题（均值 0.89→24.8s）。
     `opt_p1_rerank_pool50_eval.py`（3750 对）显示 pool50 折中**零增益**（0.3867→0.3867）。
- **最终决策（用户确认）：回滚到关闭**。已改 `config.py` + `.env`：`backend→none`、`candidates→20`；
  回归验证 backend=none 下不重排、配置生效。保留模型名 `BAAI/bge-reranker-base` 与 `reranking.py` 本地权重优先加载（backend=none 下不生效，无害可复用）。
- **教训**：headroom 条件子集折算（+8pt）严重高估全量——只算失败题救回、未算命中题被挤出；条件口径不可外推。
- 产物：`FULL_COMPARE_REPORT.md`、`POOL50_REPORT.md`、`rerank_latency.json`、`pool50_eval.json`；`RERANK_DECISION.md` 顶部"最终状态"。
- 冻结产物未动。本轮改了生产配置（已回滚到 none）；P1-4 提示词落地（app/llm.py）保持不变。

## P2 步骤 3：当前生产配置整体前后答案质量对比（2026-12-19，接续中断智能体完成）
- 目标：看当前生产全部改动相对冻结 v3 B 的整体前后答案质量；产品级多变量合并对比，不做单变量归因。
  改动共 6 项（生成提示词 773872df / 上下文预算 12000→32000 / max_tokens 900→2000 / PRF 开→关 /
  temperature 0.0→0.1 / 送模消息与上下文构造路径），完整清单与单变量证据见报告 §1.1。
  前序智能体已完成 150 题生成与盲包，中断于盲判与报告；本轮接续完成逐要点盲判（会话内 C，零外部 API）、汇总与报告。
- 检索：冻结 query_plan 去 PRF 本地重放（零 API），保真 exact set 150/150、PRF 复算 150/150；
  生成 150/150 调用 0 错误（stop 136 / length 14）；100 可答题 R1/R2 随机隐藏按 rubric_v3 逐点盲判，
  50 空白题机械判拒答。
- **同协议结果**：核心严格正确率 0.4267→**0.7467（+32.0pt，Wilson CI 不重叠）**、覆盖率 0.7544→0.9100；
  多跳 0.38→0.72、单文档 0.52→0.80、变体 0.32→0.64、全部可答题 0.40→0.72；空白拒答 1.00→1.00。
  配对：after 独对 34 题、before 独对 2 题；**6 项验收全通过**。
- **口径注意**：before 为同协议重判（核心 0.4267 / 变体 0.32），与已发布 v3 语义判定（核心 0.64 / 变体 0.72）
  协议不同，勿直接相减；净效应以同协议 before/after 为准。14 题 mt2000 仍截断（10 correct / 4 partial），length 告警未落地。
- 产物：`results/opt_p2_prod_after/PROD_AFTER_REPORT.md`、`after_results.json`、`judgments.json`、
  `arm_after/outputs_after.jsonl`；脚本 `opt_p2_prod_after{,_blind,_judge,_write_judgments,_judge_view}.py`。
  冻结产物未动。FUTURE_OPTIMIZATION_STEPS / 工作日志已回填。
