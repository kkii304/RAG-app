# 知汇 KnowledgeHub V1.2 产品优化方案（可落地版）

> 目标：把项目从"评测体系扎实的 RAG demo"补成"懂迭代、懂监控、懂用户的 AI 产品"，用于面试展示。
> 状态：**待确认**，确认后按 P0 → P1 → P2 顺序执行。
> 原则：好操作（复用现有代码与表结构，单改动可独立上线）、能体现 PM 思维（每项有用户价值、指标口径、验收标准）。

---

## 0. 边界与纪律（先约定，避免误伤）

| 不做什么 | 原因 |
|---|---|
| 不改冻结产物：`gold_v3.jsonl`、`rag_outputs*`、`freeze_manifest.json`、`heading_index.jsonl` | v2 已作废，冻结件只读是评测纪律 |
| 不重跑 B（真实 deepseek 评测） | 现有结论已落地；新 prompt 实验另开独立目录、复用冻结 query_plan 零 API |
| 不改已验证的生产参数（top_k=20 / RRF k=60 / 重写权重 / 父块扩展 / rerank 默认关） | 这些是三轮评测的结论，改了要重新验证 |
| 不改 `SYSTEM_PROMPT` 现有 11 条正文（hash `773872df`） | 已盲评通过；配置化只做"可加载/可灰度"，默认仍加载原文 |

所有数据库变更走 `app/db.py` 的 `SCHEMA` + 幂等 `_migrate_*()`，SQLite 与 Postgres 双路径都要兼容。

---

## 1. P0 速赢（价值高、改动小，优先做）

### P0-1 用户反馈入口 + 行为埋点（数据飞轮的前端入口）

**现状**：PRD 12.1 显式反馈"留空"；8.1 线上 badcase 回流"未采用（机制预留）"。评测数据全靠离线人工构造。

**改什么**

- `app/db.py` 新增 3 张表（幂等建表 + 索引）：
  - `message_feedback(id, message_id, conversation_id, user_id, kb_id, rating, reasons_json, comment, created_at)`，`rating ∈ {up, down}`，索引 `(message_id)`, `(user_id, created_at)`。
  - `qa_queries(id, message_id, user_id, kb_id, workspace_id, question_hash, generated_by, model, prompt_version, citation_count, latency_ms, finish_reason, created_at)`，索引 `(user_id, created_at)`, `(kb_id, created_at)`。
  - `qa_events(id, query_id, event_type, payload_json, created_at)`，`event_type ∈ {citation_open, save_note, regenerate}`，索引 `(query_id, event_type)`。
- `app/main.py` 新增 3 个接口：
  - `POST /api/messages/{message_id}/feedback` — 校验 message 归属（JOIN conversations WHERE user_id=当前用户），写 `message_feedback` + `qa_events`。
  - `POST /api/qa/events` — 通用行为埋点，校验 query 归属后写 `qa_events`。
  - 现有 `ask()`（2147 行）在 `answer_question` 前后计时，写一条 `qa_queries`（prompt_version / finish_reason / latency 从返回值取，见 P0-2、P1-2）。
- `static/app.js`：`messageMarkup`（约 1413 行）回答下方加"👍 有帮助 / 👎 有问题"按钮，点踩弹出原因多选（答非所问 / 引用错 / 漏要点 / 无据臆测 / 其他）；`citationMarkup`（1761 行）点击时上报 `citation_open`；保存笔记时上报 `save_note`。
- `static/app.css` 补按钮与弹层样式。

**指标口径（这就是 PM 思维的落点）**
- 回答接受率 = 有 👍 或 `save_note` 的 query 数 / 总 query 数。
- 引用可打开率 = 有 `citation_open` 事件的 query 数 / 有引用的 query 数。
- 点踩率 = 👎 数 / 总反馈数；按 `reasons_json` 归因，直接对接 `error_taxonomy_v3.csv` 的分类。

**验收**：给用户回答点踩后，数据库能查到对应 feedback 行与原因；管理员能按日统计三类指标。

**面试话术**：*"离线评测告诉我模型能力上限，线上反馈告诉我真实用户在哪里失望——我把每个用户变成了标注员。"*

---

### P0-2 监控告警 + finish_reason 可观测（PRD 自列为最高优先级低成本改进）

**现状**：PRD 11 章已知缺陷 `finish_reason=length` 14/150 题；`_post_chat_payload` 不检查 finish_reason；`/api/health` 只看 db+worker；无正式告警。

**改什么**

- `app/llm.py`：`LlmResult` 增加 `finish_reason` 与 `prompt_version` 字段；`generate_with_llm` 从响应体读取 `finish_reason` 与 `usage`（token 数）；`_post_chat_payload`（62 行）不再静默忽略截断。
- `app/answering.py`：`answer_question` 把这两个字段透传进返回 dict（现有返回结构已含 warning/citation_info，追加即可）。
- `app/main.py`：`ask()` 把 `finish_reason` 写入 `qa_queries`（P0-1）；`/api/health`（498 行）返回体增加 `metrics` 段：近 1 小时 query 数、失败数、`finish_reason=length` 次数、p95 延迟。保留原有 db+worker 健康判定与 200/503 逻辑。
- 新增 `scripts/check_quality_alerts.py`：定时读 `qa_queries`，当"近 1h 点踩率 > 20%"或"截断数 > 5"时，复用 `app/mailer.py` 发告警邮件。Caddy/ crontab 挂载即可。

**验收**：人为触发一次截断，metrics 里能查到；告警脚本能发出邮件。

**面试话术**：*"我不只看功能能不能跑，还看它跑得怎么样——把已知缺陷变成可告警信号，而不是记在 PRD 的'已知缺陷'里。"*

---

### P0-3 补齐产品基本功文档（半天工作量，直接消除面试显性缺口）

**现状**：PRD 1.3 竞品分析"留空"、第四章系统流程图"留空"、2.2 数据需求全是"指标建议未内置"。

**改什么**（纯文档，新增 3 份，不改动 PRD 冻结表述）

- `docs/COMPETITIVE_ANALYSIS.md`：Dify / FastGPT / Notion AI / 企业知识库 4 个竞品，按"引用溯源、私有化部署、团队协作、成本"四维对比，明确差异化定位。
- `docs/SYSTEM_ARCHITECTURE.md`：上传 → 解析/OCR → 切片 → BGE+BM25 双路召回 → RRF → query rewrite/PRF → 父块扩展 → 生成 → 引用校验，画成流程图与文字说明。
- `docs/METRICS_DEFINITION.md`：1 个北极星（**有引用可核对的有效问答率** = 有有效引用 且 未被点踩 的 query 占比）+ 3–5 个关键指标（登录成功率、资料处理成功率、引用可打开率、回答接受率、健康检查可用率），逐个写清口径与数据来源。

**面试话术**：*"指标不是罗列，是取舍——北极星选'有引用可核对的有效问答率'，因为它同时约束了检索质量、幻觉和用户体验。"*

---

## 2. P1 飞轮与可运营（价值高、需分小步上线）

### P1-1 Badcase 自动回流飞轮

**现状**：`error_taxonomy_v3.csv` 已建但只离线用，线上反馈无回流路径。

**改什么**

- `app/db.py` 新增 `badcase_queue(id, feedback_id, message_id, error_type, severity, status, created_at)`，`status ∈ {pending, triaged, fixed, regressed}`，`severity ∈ {P0, P1, P2}`。P0-1 的 👎 反馈自动入队（写 feedback 时同步写 queue）。
- 新增 `scripts/export_badcases.py`：把 `pending` 的 badcase 导出到 `evaluation/badcases/online/`（**独立目录，不碰冻结集**），字段对齐 `error_taxonomy_v3.csv`，可直接被 A/C 角色消费。
- 回归门禁：新增 `scripts/run_regression.sh`，覆盖原有 21 题 smoke set + 从 badcase 提炼的回归题；规定"每次 prompt/检索变更前必须全绿"。

**P0/P1/P2 分级**：P0 密钥泄露 / 严重幻觉当天修；P1 漏要点、误拒答本周修；P2 排版/冗余进 backlog。

**验收**：一条 👎→ 自动进 queue → 能导出成评测格式 → 修完标记 fixed 且回归通过。

**面试话术**：*"我设计了'反馈→归因→入集→回归→上线'的闭环，让 badcase 变成飞轮燃料，而不是一次性工单。"*

---

### P1-2 Prompt 配置化 + 灰度回滚

**现状**：`SYSTEM_PROMPT` 硬编码在 `app/llm.py:15`，改一次要发版；A/B 只有离线盲评。

**改什么**

- `app/db.py` 新增 `prompt_registry(id, name, version, content_hash, content, status, created_by, created_at)`，`status ∈ {active, canary, archived}`。初始化时把现有 11 条 prompt 原文（hash `773872df`）写入并设为 active。
- `app/llm.py`：`generate_with_llm` 支持可选 `prompt_version` 参数，从 registry 加载；**缺省仍回退硬编码常量**（保证不破坏现有行为）。
- `app/main.py`：`ask()` 按工作区/用户分流读 active 或 canary 版本；`qa_queries.prompt_version` 记录本次实际用的版本。
- 新增管理接口 `GET/POST /api/admin/prompts`：查看版本、切换 canary、一键回滚到 active。
- 灰度纪律：新 prompt 先 5% 流量，观察点踩率与引用可打开率，无异常再全量；实验产物放独立目录，不重跑 B。

**验收**：能在不发版情况下切换 prompt 版本；每次回答能查到用的哪个版本；一键回滚生效。

**面试话术**：*"离线盲评管上线前，灰度管上线后——我把 prompt 从研发资产变成了产品可运营资产。"*

---

### P1-3 置信度 / 证据充分度提示（体验层，成本极低）

**现状**：PRD 9.2 置信度评分"未采用"；第十章"用户反馈入口/人工介入入口 留空"。

**改什么**

- 前端 `static/app.js` 的 `messageMarkup`：回答上方显示"基于 N 处原文"标签；`citation_info.fallback_applied=true` 时显示"引用依据较弱"提示；`finish_reason=length` 时显示"回答可能被截断，可重试"。
- 失败/低证据场景加"重新生成"按钮（调用现有 `ask()`，带 `regenerate` 事件）。

**验收**：空白题、截断回答、弱引用三种场景前端都有明确提示。

**面试话术**：*"AI 产品的核心是管理用户预期——把不确定性显性化，比假装确定更可信。"*

---

## 3. P2 安全护栏（价值中高、可排期）

### P2-1 运行时输入/输出护栏

**现状**：输入侧只靠 system prompt 第 1 条"忽略注入指令"；输出侧只有 `redact_secret` 处理密钥与 Bearer token。

**改什么**

- `app/security.py` 新增 `detect_injection(text)`：正则匹配常见注入模式（"忽略以上指令 / ignore previous / 输出 system prompt / 扮演开发者模式"等），命中写 `audit_events` 并在回答里加 warning，不硬阻断（避免误伤正常提问）。
- 输出侧：`app/answering.py` 返回前对 `expanded_answer` 跑 PII 正则（手机号 / 身份证 / 邮箱）+ 复用 `redact_secret`。
- `app/main.py` 的 `ask()`：复用 `SlidingWindowLimiter`，加 per-user 问答限流（如 30 次/分钟），超限返回 429 + `Retry-After`。现有 limiter 只用于登录相关（431 行），问答链路尚未接入。
- 成本：`qa_queries` 增加 `prompt_tokens / completion_tokens`，管理员看板按工作区汇总；防止余额耗尽（评测期曾发生）。

**验收**：注入样本被标记；手机号/密钥不外显；超频请求返回 429。

**面试话术**：*"提示词里的防御是君子协定，运行时护栏才是纵深防御——而且限流既是安全也是成本兜底。"*

---

### P2-2 多轮对话评测集（补齐能力验证）

**现状**：PRD 8.3 多轮"留空"，但产品已有 query rewrite 消解指代的能力，却没测过。

**改什么**：在独立目录 `evaluation/datasets/marxism_v3_multiturn/` 构造 20–30 组两轮问答（指代消解 / 追问补充 / 主题切换），复用现有 A（gold）/C（盲评）角色口径，零外部 API。不并入冻结集。

**验收**：能给出多轮场景的 Hit@K 与正确率，作为能力展示。

---

## 4. 执行顺序与验收门禁

| 阶段 | 内容 | 前置 | 上线门禁 |
|---|---|---|---|
| P0-1 | 反馈 + 埋点 | 无 | 三张表建成、接口可用、前端入口可见 |
| P0-2 | 监控 + finish_reason | P0-1（写入 qa_queries） | 截断可见、告警可发 |
| P0-3 | 文档三件套 | 无 | 三份文档入库 |
| P1-1 | Badcase 飞轮 | P0-1 | 回流链路端到端跑通 |
| P1-2 | Prompt 配置化灰度 | P0-2 | 版本可切换可回滚、不破坏默认行为 |
| P1-3 | 置信度提示 | P0-2 | 三种场景提示正确 |
| P2-1 | 安全护栏 | P0-2 | 注入/PII/限流三类测试通过 |
| P2-2 | 多轮评测集 | 无 | 独立目录产出报告 |

**总纪律**：每步独立可回滚；任何涉及模型/检索参数的变更，都走"独立目录实验 → 盲评 → 灰度 → 回归门禁"，不动冻结产物、不重跑 B。

---

## 5. 请确认执行范围

- [ ] **A. 只做 P0**（速赢三件套：反馈埋点、监控告警、文档三件套）
- [ ] **B. 做 P0 + P1**（再加 Badcase 飞轮、Prompt 灰度、置信度提示）
- [ ] **C. 全做 P0+P1+P2**（含安全护栏、多轮评测集）
- [ ] **D. 自定义**（请说明要增删哪些项）

确认后我按上表顺序逐项执行，每完成一项给出变更文件清单与验收结果。
