# 第二轮 RAG 评测执行方案（已批准，执行中）

- 文档状态：**用户已于 2026-12-16 批准「就按这个方案来，开始吧」，现按本方案执行**。阶段 0 决议见 `evaluation/datasets/marxism_v2/decisions_stage0.json`。
- 编写时间：2026-12-16；同日修订一次
- 基线：第一轮冻结结果（`codex/rag-evaluation` 分支 `a21789f`），见 `evaluation/results/ROUND1_SUMMARY.md`
- 角色分配（用户已定）：**A（构造 gold 与题目）= 会话内智能体；C（盲评）= 会话内智能体；B（真实 RAG 运行）= 现有程序 + deepseek-chat**
- **2026-12-16 修订**：用户决定**第二轮不使用英文文献作为知识源**，语料收敛为 10 篇中文论文；跨语言能力与两臂对照实验降级为「后续独立实验」（附录 A），**不纳入本轮**。

---

## 0. 前置事实核查（已完成，只读）

### 0.1 知识源目录：`D:/评测文档/`

`evaluation/datasets/marxism_v1/dataset.json` 的 `corpus_root = "../../../../评测文档"` 正指向该目录，即第一轮语料的受控目录。现有 13 个 PDF，第二轮**只纳入 10 篇中文论文**：

| 文件 | 页数 | 语言 | 文本层（前 3 页抽样） | 第二轮是否纳入 |
|---|---|---|---|---|
| 知识源_马原书.pdf | 364 | 中 | 813 字符，文本层极差（第一轮靠 OCR） | **排除**（用户明确：马原书不再作为知识源） |
| Hegel and the Failure of Civil Society.pdf | 40 | 英 | 3,872 字符，全 ASCII，文本层完好 | **排除**（用户决定本轮不用英文文献） |
| alinated citizens.pdf | 17 | 英 | 9,052 字符，全 ASCII，文本层完好 | **排除**（同上） |
| 《德意志意识形态》中的市民社会概念(上)_韩立新.pdf | 12 | 中 | 4,893 字符 / CJK 3,966 | 纳入 |
| 从国家到市民社会_马克思思想的重要转变——以马克思《黑格尔法哲学批判》为研究中心_韩立新.pdf | 11 | 中 | 6,127 / 4,785 | 纳入 |
| 从国家到市民社会——《论犹太人问题》和《〈黑格尔法哲学批判〉导言》研究_韩立新.pdf | 7 | 中 | 6,482 / 4,563 | 纳入 |
| 再论马克思对黑格尔法哲学的批判_张双利.pdf | 8 | 中 | 5,164 / 3,923 | 纳入 |
| 论马克思对黑格尔市民社会辩证法的批判_黄志军.pdf | 6 | 中 | 7,955 / 3,865 | 纳入 |
| 青年马克思从国家批判到市民社会批判的转变研究.pdf | 7 | 中 | 5,407 / 2,683 | 纳入 |
| 马克思对黑格尔市民社会理论的批判与超越.pdf | 5 | 中 | 4,663 / 2,688 | 纳入 |
| 马克思市民社会概念的演变逻辑.pdf | 7 | 中 | 5,088 / 2,836 | 纳入 |
| 马克思法哲学批判的完成与"无产阶级"的出场_文兵.pdf | 9 | 中 | 6,438 / 3,416 | 纳入 |
| 黑格尔市民社会的结构与特征_张东辉.pdf | 31 | 中 | 3,555 / 1,606 | 纳入 |

**结论：10 篇纳入，全部中文、全部有可提取文本层，无需 OCR 全文识别；合计约 103 页（不含马原书）。**

`OCR_BACKEND=auto`、`OCR_LANGUAGE=`（空＝系统默认语言），仅当解析发现扫描页时才触发 OCR；阶段 1 分层抽检 ≥20 页确认无扫描页即可关闭该风险。

**这批语料对「检索太简单」的改善是结构性的**：10 篇同主题（市民社会、异化、黑格尔法哲学批判）论文，同一概念在十几篇里反复出现、表述相近但结论不同，天然构成**近邻干扰与同名异义消歧**场景；比起第一轮「单本教材 + 证据 chunk 单一或相邻」，检索难度会有实质提升，且不需要引入跨语言问题。

### 0.2 当前生效配置（本轮沿用，不改）

```
EMBEDDING_BACKEND=local, EMBEDDING_LOCAL_MODEL=BAAI/bge-small-zh-v1.5, DEVICE=cpu
EMBEDDING_QUERY_PREFIX=为这个句子生成表示以用于检索相关文章：
RETRIEVAL_LEXICAL_WEIGHT=1.0, VECTOR_WEIGHT=1.5, RRF_K=60, RERANK_BACKEND=none
CHUNK_SIZE=700, CHUNK_OVERLAP=100, CONTEXT_MAX_CHARS=12000
query_rewrite / PRF / coverage fusion = on;  top_k=20（B 运行显式传入）
工作区模型配置 = https://api.deepseek.com/v1 / deepseek-chat
```

### 0.3 分支现状（重要，动手前需确认）

当前工作区在 **`master`**（`3e12fd2`），而第一轮的 `evaluation/handoff/`、`EXECUTION_PLAN.md`、`STATUS.md`、C 阶段全部产出都在 **`codex/rag-evaluation`**（`a21789f`）。第二轮建议在该分支上新建 `codex/rag-evaluation-v2` 或直接用新目录 `evaluation/datasets/marxism_v2/`，**不改第一轮任何冻结文件与哈希**。

---

## 1. 英文文献的处理结论：本轮不纳入

用户已明确「第二轮先不用英文文献作为知识源，用其他的」。因此：

- 本轮语料 = 上表 10 篇中文论文；`corpus_manifest.jsonl` 与所有 `allowed_document_ids` **不含**两篇英文 PDF。
- **不改任何检索配置**：不换 `bge-m3`、不放开 query planner 的「不改变语言」规则、不做双语术语表、不给英文文档加中文元数据。
- 由此本轮**不存在跨语言召回问题**，评测结论的适用边界为「中文知识源 + 中文提问」。报告需写明这一边界，不得外推到多语场景。
- 之前做的技术核查（为什么中文提问召回不了英文文档）保留为**附录 A 的背景依据**，供后续独立实验使用，不影响本轮任何步骤。

这样做还有一个评测设计上的好处：主线 v2 与第一轮的**被测系统完全一致**（同 embedding、同检索参数、同生成模型），只换了语料和题目，所有指标差值可以干净地归因到「知识源变多、题目变难」，符合执行计划阶段 13「每次只改变一个主要因素」。

---

## 2. 逐步执行方案（对齐 `EXECUTION_PLAN.md` 阶段 0–14）

执行者：我＝会话内智能体（A / C / E）、真人＝用户或指定评审、程序＝现有脚本、deepseek＝B 阶段 API。

| 步 | 阶段 | 做什么 | 执行者 | deepseek API | 产出 / 门禁 |
|---|---|---|---|---|---|
| 0 | 冻结范围与口径 | 记录 10 篇中文 PDF 的 SHA-256、页数、使用权限；确定题型配额；建运行清单模板 | 我 | **否** | `corpus_manifest.jsonl`、`dataset.json`(v2)、决议记录 |
| 1 | 语料 / OCR / 解析 | pypdf 抽取文本层；分层抽 ≥20 页人工校验解析质量；仅扫描页触发 OCR | 程序＋真人抽检 | **否** | `ocr_audit.json`、解析报告；文本层合格率门禁 |
| 2 | 切块 / 索引 / 证据映射 | 沿用 700/100，生成 chunk manifest、index_version、embedding 模型 revision；建立「证据 → chunk_id」稳定映射 | 程序 | **否**（本地 CPU embedding） | `chunk_manifest.jsonl`、`page_map.jsonl`、`index_version` |
| 3 | 10 个种子问答 | 人工构造覆盖不同文档/章节/题型的种子题 | 我 | **否** | `seed_10.jsonl` + 审核记录 |
| 4 | 50 题试点 | 构造试点题并审核；校准 rubric 与 `acceptable_answers` 口径 | 我构造 / 真人审核 | **否**（本轮 A 由我做，不启用 `generate_pilot_50.py`；该脚本若启用会调 deepseek） | `pilot_50_candidate.jsonl`、审核记录 |
| 5 | A 构造核心题 + 变体 | 构造正式题目与口语变体；重点加**跨文档多跳、同名异义消歧、近邻概念难空白题**；填充 `acceptable_answers` 避免"答得更好被误判" | 我 | **否** | `gold_v2.jsonl`、`gold_v2_variants.jsonl` |
| 6 | gold 审计与冻结 | schema 校验、证据可追溯、空白题 100% 复核、必需要点标注、生成哈希 | 我＋真人审核 | **否** | `gold_v2_manifest.json`、冻结哈希 |
| 7 | 划分 / 盲化 / 冻结 | dev/test/adversarial 划分、无 test/dev 证据泄漏检查、生成 `questions_blind_all.jsonl`（含 `allowed_document_ids`）、冻结清单记录 commit 与文件哈希 | 我 | **否** | `questions_blind_all.jsonl`、`split_manifest.jsonl`、冻结清单 |
| 8 | **B 运行真实 RAG** | `run_b_eval.py --run-id gold_v2_b --top-k 20`，逐题：query rewrite → 检索 → 送模生成 → 保存完整输出；10% 分层样本重复 2–3 次测非确定性 | 程序 + **deepseek** | **✅ 唯一调用阶段** | `config.json`、`rag_outputs.jsonl`、`cache/`、`retrieval_trace`、延迟/token/异常 |
| 9 | 检索层单独评测 | Recall@K、FullEvidenceRecall@K、MRR、nDCG、ContextPrecision、重复 chunk、延迟；在 dev 上做 K=1/3/5/8/10/20 选择后冻结 | 程序 | **否** | `retrieval_metrics.json`、`retrieval_failures.jsonl`、top-K 记录 |
| 10 | 生成答案与引用评测准备 | 引用 ID 有效性、引用内容是否支持主张、简洁性等数据准备；空白题指标单独算 | 我 / 程序 | **否** | `citation_audit.jsonl`、`answer_scores.jsonl` |
| 11 | **C 盲评** | 构建盲评包（剥离 model、B prompt、温度、检索配置名、配置哈希、版本标签、baseline/optimized）；按 `c_judge_prompt_v1` 六维 1–5 + verdict 逐题评；空白题、变体单独统计 | 我（会话内） | **否** | `judgments.jsonl`、`blank_judgments.jsonl`、`variant_judgments.jsonl`、`config.json` |
| 12 | 人工盲评与校准 | ≥60 题或总量 20%（取大）、过采样部分正确/错误/空白题、≥20 题双评审；算 QWK/ICC | **真人** | **否** | `inter_rater_agreement.json`；<0.6 改 rubric 重评，验收 ≥0.7 |
| 13 | 错误归因与配置对比 | 每个失败归入 OCR/切块/召回/排序/多查询/上下文裁剪/生成遗漏/过度推断/引用不支持/拒答错误；与第一轮做**同系统**对照 | 我 | **否** | `error_taxonomy.csv`、`comparison.json`、`regression_report.md` |
| 14 | 统计报告与发布判断 | Wilson 95% CI、paired bootstrap（2000–5000 次、固定种子）、分组报告、多重比较校正；生成 ABC 对照总表与最终报告 | 我 | **否** | `judge_summary.json`、`ROUND2_SUMMARY.md`、`ABC_对照总表.html` |

### deepseek API 调用点汇总（本轮不变）

| 环节 | 调用位置 | 次数 | 阶段 |
|---|---|---|---|
| 查询改写 | `prepare_answer_context` → `build_query_plan` → `generate_chat`（`QUERY_PLANNER_SYSTEM_PROMPT`） | 1 次/题 | 8 |
| 答案生成 | `run_b_eval.py` → `generate_chat`（`PROMPT`，temperature=0.0，max_tokens=900） | 1 次/题 | 8 |
| 非确定性重复运行 | 10% 分层样本 ×2–3 次，每题同样 2 次调用 | ≈ +0.2–0.3 × 题数 | 8 |
| A 候选生成（第一轮用过） | `generate_pilot_50.py` → `generate_chat`（268 个 prompt 缓存） | **本轮不启用**：A 由我做 | — |
| Embedding / rerank / 检索 | 本地 `bge-small-zh-v1.5` CPU；rerank=none | 0 | — |
| C 盲评 / 统计 / 校准 | 会话内智能体 + 真人 | 0 | 11–14 |

**估算**：若第二轮 300 题 → 阶段 8 约 600 次生成/改写调用 + 重复样本约 60–90 次，合计约 **660–690 次** deepseek 请求。缓存按 `cache/{question_id}.json` 落盘，断点续跑不重复调用；换 `--run-id` 即全新缓存，会重新计费。

---

## 3. 开始之前需要你拍板的事项

1. **语料范围确认**：10 篇中文论文，排除马原书与 2 篇英文文献（本方案已按此写，若你另有新增文件请给我）。
2. **题目规模与配额**：总题数、dev/test/adversarial 比例、跨文档多跳占比、空白题与变体数量；建议大幅提高跨文档多跳与消歧题占比（第一轮多跳仅 30 题、@5 全证据召回 47.5%，是真正的难点）。
3. **题目由谁出**：按已定分工由我（A）全量构造、真人审核；若你会另附题目文件，请给 schema。
4. **切块与 index 版本**：沿用 700/100 还是改为新参数（改动会与 v1 索引不可比）。
5. **分支策略**：确认在 `codex/rag-evaluation` 上建 v2 分支 / 新目录，避免 master 上出现孤立文件。
6. **rubric 与评分 prompt**：沿用 `scoring_rubric_v1.md` + `c_judge_prompt_v1.md`，还是按"答得比标准答案更好"的场景出 v2 版（需保留 prompt 哈希以便溯源）。

## 4. 不变的原则

- 不重新运行第一轮 B；不改 `gold_300.jsonl`、第一轮 `rag_outputs.jsonl` 及其哈希。
- 本轮语料仅中文文献，检索配置与第一轮一致，保证同系统可比性。
- B 必须运行真实系统，答案不得由我或任何人工撰写（执行计划 2.3）。
- C 不接触 B 的生成模型身份、prompt、温度、检索配置名与版本标签（盲评隔离）。
- 第二轮所有实验走独立目录与配置；`config.json` 记录 provider、请求模型名、API 返回模型名、prompt 哈希、温度、top_p、max_tokens、seed、运行时间、git commit。
- C 是盲评、不是人工金标准；发布判断以阶段 12 人工校准（QWK/ICC ≥0.7）为准。

---

## 附录 A：后续独立实验（**不纳入第二轮**，仅存档）

用户已同意记录「两臂对照实验」方法，但因本轮不用英文文献，该实验延后到后续轮次单独开展，不占用本轮步骤、不调用本轮 API、不影响本轮 config。

### A.1 背景：为什么中文提问召回不了英文文档

| 环节 | 实现 | 为什么跨不了语言 |
|---|---|---|
| 词面 BM25 | `app/text.py`: `[a-zA-Z0-9_]+|[中文]+`，中文切 bigram、英文切词 | 中文 query 的 bigram 与英文 chunk 的单词**零交集** |
| 稠密向量 | `BAAI/bge-small-zh-v1.5`（中文单语，512 维）+ 中文 query 前缀 | 英文 chunk 被中文单语模型编码，无跨语言对齐 |
| 查询改写 | `QUERY_PLANNER_SYSTEM_PROMPT` 规则 4「不改变语言」；`DOMAIN_EXPANSIONS` 全中文 | deepseek 改写不会产出英文查询 |
| RRF 融合 | 只按排名融合两路 | 不产生新的语义能力 |

英文文件本身**能读**：两篇英文 PDF 文本层完好，分词器支持 ASCII 单词，生成 Prompt 规则 6「使用与问题相同的语言」允许中文答案引用英文证据。缺的是语义桥梁。

### A.2 两臂对照设计（每次只改一个主要因素）

用**同一套冻结 gold**，分两条运行线：主线配置不变（与第一轮可比）／对照臂只改一个因素；两臂在相同题目集合上比较 `FullEvidenceRecall@K`、严格正确率、引用支持的差值，差值即该因素的净收益，用 paired bootstrap 算差值 CI。

| 顺序 | 改什么 | 代价 | 能回答什么 |
|---|---|---|---|
| 先 | 中英术语对照表，让中文问题额外生成英文扩展查询（确定性规则，零 API、不重建索引） | 几十行规则 | 瓶颈在查询侧还是 embedding 侧 |
| 后（按需） | 换 `BAAI/bge-m3`，重建 chunk 向量与索引 | 重测 top-K、CPU 更慢，但本地零 API | 真正的跨语言语义召回上限 |

不推荐「放开 planner 让 deepseek 翻译」：每题 +1 次 API，且 query rewrite 属于被测系统本身，LLM 翻译引入不可复现的采样行为，会把实验标的与被测对象改混。备选但更贵的方案还有：给英文文档加中文标题/关键词元数据（主题级词面桥）。

### A.3 若将来要做，gold 必须先有跨语言题

这是成败前提：需要一类「中文提问 + required evidence 在英文文档」的题，`allowed_document_ids` 含英文文档、`qrels` 与 `required` 标到英文 chunk、`gold_evidence` 放英文原文；rubric 需补充「证据语言与答案语言不同不构成不忠实」。**没有这类题，换什么模型都测不出跨语言能力**（第一轮 gold 的 evidence 全在中文马原书里）。

### A.4 可比性提醒

换 embedding 之后，对照臂的检索指标不能与第一轮做同系统对比，报告必须标注「不同被测系统」，只在两臂之间用相同题目集合算差值。
