# 多轮对话评测集（V1.2，独立目录）

## 目的
补齐 PRD 8.3「多轮对话评测集留空」缺口。产品已具备 query rewrite 消解指代、多轮上下文能力，但 v3 正式题库以单轮为主，缺少针对多轮能力的验证。本评测集在独立目录构造，不并入冻结集、不改动任何冻结产物。

## 数据集
- 文件：`multiturn_v1.jsonl`（24 组两轮对话）
- 生成脚本：`build_multiturn.py`（可复现，改口径后重跑）
- 场景分布：指代消解 8、追问补充 12、主题切换 4
- 每条结构：`history`（第一轮 user+assistant）、`question`（第二轮，评估目标）、`gold_answer`/`acceptable_answers`（复用 v3 事实要点）、`expected_evidence_document`、`scene`

## 三类场景
1. **指代消解（coreference）**：第二轮用"它们/这一分歧/前者"等指代第一轮主体，检验 query rewrite 的指代消解。
2. **追问补充（followup）**：第二轮在第一轮基础上追问更细维度，检验上下文延续与证据补充。
3. **主题切换（topic_switch）**：第二轮明显换主题，检验系统不被 history 带偏。

## 评分口径
- 仅评估第二轮回答；A（构造 gold）与 C（盲评）由会话内智能体执行、零外部 API。
- 沿用 `evaluation/configs/scoring_rubric_v3.md` 的六维评分与 verdict 判定。
- 指标：第二轮要点覆盖率、正确率、误拒答率；与 v3 单轮基线分开报告，不直接混算。

## 执行方式（遵守项目纪律）
- 不重跑 B：如需真实 RAG 输出，复用冻结 query_plan 做零 API 重放；或在独立目录做小规模 B 实验，不动冻结产物。
- 本轮仅交付数据集与口径，实际 B 运行与盲评按用户决定排期。

## 状态
- [x] 数据集构造（24 组）
- [ ] B 运行（复用冻结 query_plan 或独立小规模实验）
- [ ] C 盲评与报告
