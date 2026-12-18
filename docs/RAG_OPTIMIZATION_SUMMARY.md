# RAG 优化流程与结果总结

- 更新日期：2026-12-18
- 代码优化基线：`master` / `7d988e7`
- 正式评测分支：`codex/rag-evaluation-v2` / `f87237f`
- 适用范围：知汇知识库文档入库、检索与问答链路
- 文档定位：汇总已完成的功能优化、实验结论、量化结果、当前默认配置及下一步建议

> 结论先行：RAG 基础链路已经完成从“结构简单、关键词主导”的 MVP 到“结构感知切块、BGE 语义向量、混合检索、可选重排、父上下文与引用校验”的升级。小型回归集指标接近饱和；150 题正式评测显示，当前主要瓶颈已经从“能否召回”转向“复杂跨文档问题能否完整覆盖并正确生成”。

---

## 一、优化目标与原则

本轮优化围绕以下目标推进：

1. 提高文档切分质量，保留标题、页码、工作表、表格和章节关系。
2. 让无 LLM 环境也具备基本的查询改写、追问补全和扩展召回能力。
3. 用真实语义向量替换哈希向量作为默认 Embedding。
4. 改善 BM25 与 Dense 的融合方式，解决纯语义命中被过滤的问题。
5. 在不改变用户可见引用的前提下，为 LLM 提供更完整的父上下文。
6. 对模型、切块、K 值、重排、上下文和答案质量进行可复现评测。

遵循的原则：

- 原始问题始终保留，不被 rewrite 覆盖。
- 检索展示与 LLM 上下文分开处理，引用必须能追溯到命中子块。
- 模型或策略变化写入版本标识，旧向量不会被静默混用。
- 每次只改变一个变量，并在冻结评测集上对照。
- 对没有收益的方向及时停止，不继续堆叠复杂度。

---

## 二、最终 RAG 链路

```text
文档上传
  ↓
格式解析 / OCR
  ↓
结构感知切块 recursive_v3
  ↓
BGE-small-zh-v1.5 Embedding（失败回退哈希）
  ↓
BM25 + Dense 双路召回
  ↓
加权 RRF 融合
  ↓
Query rewrite / expansion / PRF / coverage fusion
  ↓
可选 Cross-Encoder Rerank
  ↓
父上下文扩展、去重、字符预算
  ↓
LLM 或本地抽取式回答
  ↓
引用合法性校验
```

---

## 三、代码优化过程

### 3.1 文件解析与 Chunking

#### 初始状态

- Chunk 参数写死为 `900` 字符，overlap `140` 字符。
- 主要按解析单元切开，短段落不会合并。
- DOCX 标题只作为前缀，缺少完整标题路径。
- DOCX 表格顺序可能偏离原文。
- Excel/CSV 续块不会重复表头。

#### 已实施优化

- 引入 `langchain-text-splitters`，拆分逻辑迁移到独立的 `app/chunking.py`。
- 默认参数调整为：
  - `CHUNK_SIZE=700`
  - `CHUNK_OVERLAP=100`
- 中文/英文标点递归切分，优先保留段落和句子边界。
- 同一标题下的短段落自动合并。
- PDF 页面、PPT 幻灯片、Markdown 章节、表格块不跨结构混合。
- DOCX 维护标题栈，生成完整 `heading_path`。
- DOCX 段落与表格按原文顺序解析。
- Excel/CSV 首行识别为表头，续块重复表头。
- 长表格切分后，每个派生 chunk 都重复表头。
- 为每个 chunk 保存最多 2,400 字符的局部 `parent_text`。
- Chunk 策略标记为 `recursive_v3`，数据库保存策略和配置哈希。
- 新增 SQLite/PostgreSQL 自动字段迁移和索引重建脚本。

#### 结果

- 页码、段落、幻灯片、工作表、标题路径和父章节可追溯。
- 表格续块保持列语义。
- 文档结构切分问题得到系统化解决。

### 3.2 Embedding

#### 初始状态

- 未配置外部 Embedding 时使用 `local_hash_v1`。
- 哈希向量是词法哈希，不具备真正的语义理解能力。
- 查询和文档使用相同编码方式。

#### 模型评估

在 12 篇文档、33 个问题的评测集上比较：

| 模型 | 维度 | Dense Recall@5 | Dense MRR |
|---|---:|---:|---:|
| `local_hash_v1` | 384 | 0.9091 | 0.7980 |
| `BAAI/bge-small-zh-v1.5` | 512 | **0.9697** | **0.8217** |

选择 `BAAI/bge-small-zh-v1.5` 的原因：

- 中文效果和体积/延迟平衡较好。
- CPU 即可运行。
- 512 维向量存储成本可控。
- 相比哈希向量有明显语义召回提升。

#### 已实施优化

- 默认后端改为 `local`。
- 文档侧直接编码。
- 查询侧添加 BGE 检索指令：

```text
为这个句子生成表示以用于检索相关文章：
```

- 向量统一归一化。
- 模型只加载一次，并在进程内缓存。
- 本地模型不可用时回退到哈希向量。
- 保留 `api`、`hash`、`auto` 后端。
- `embedding_source` 包含模型名和查询指令版本。
- 模型切换后，旧向量会被识别为过期并提示重建。
- 新增安全重建脚本，默认 dry-run，只有 `--apply` 才修改数据。

#### 运行性能

- 第一次加载模型约 11–17 秒，受机器与缓存状态影响。
- 进程预热后单查询约 22 ms。
- 已缓存模型时再次启动明显加快。

### 3.3 Query Rewrite / Expansion

#### LLM 模式

- 读取最近 6 条会话历史。
- 一次 LLM 调用返回：
  - `standalone_query`
  - 最多 2 个扩展查询
- Prompt 要求消解指代、保持原意、不回答问题、不补充事实。
- 原问题始终保留。
- 多路结果使用加权 RRF：
  - 原问题 `2.0`
  - rewrite `1.5`
  - expansion `1.0`
- API 返回完整 `query_plan`。

#### 无 LLM 回退

- 指代追问用上一轮用户问题补全：
  - 它、这个、那个、上述、同一、刚才、前面等。
- 复合问题本地拆分：
  - 分别、各自、以及、还有、逗号、分号、部分“和/与”结构。
- 增加领域同义词：
  - 负责人 → 项目经理
  - 权限 → 访问控制 / 授权范围
  - 阻塞项 → 风险项 / 待解决问题
  - 发布时间 → 发布日期 / 上线时间
- 增加 PRF：
  - 首轮 Top 3 作为种子。
  - 提取高区分度词项。
  - 最多扩展 6 个词项。
  - 发起第二轮召回，权重 `0.75`。
- 增加覆盖率融合：
  - 为复合问题的每个子查询保留至少一条最终证据。

#### 小型召回集结果

在 10 条复合/追问问题上：

| 方案 | Top 3 MRR | Top 3 关键词命中率 | Top 5 MRR |
|---|---:|---:|---:|
| 仅原问题 | 0.7833 | 0.90 | 0.7833 |
| 本地 Query Planning | 0.8000 | 0.90 | 0.8000 |
| 加 PRF | 0.9000 | 0.90 | 0.9000 |
| PRF + Coverage | **0.9000** | **1.00** | **0.9000** |

Recall@5 在该小型数据集上为 `1.0`，已饱和；收益主要体现在排名和复合覆盖。

### 3.4 Vector Retrieval 与 Hybrid Fusion

#### 初始问题

- 原混合分数中 BM25/词面特征权重较高，向量权重只有 `0.16`。
- 只要词面覆盖非零，纯向量命中但字面不重合的结果会被过滤。
- 多个 query 会重复解析全部 chunk、token 和 embedding JSON。

#### 已实施优化

- 将 BM25 与 BGE Dense 改为独立双路召回。
- 使用加权 RRF 融合：
  - `RETRIEVAL_LEXICAL_WEIGHT=1.0`
  - `RETRIEVAL_VECTOR_WEIGHT=1.5`
  - `RETRIEVAL_RRF_K=60`
- 删除“词面覆盖非零就过滤纯语义结果”的逻辑。
- 多 query 候选池默认提升到 40，最多 100。
- 预解析 token、向量矩阵和候选索引。
- 索引缓存最多保存 4 个知识库快照。
- 小于 2,000 chunks 时使用精确 NumPy 向量计算。
- 达到 2,000 chunks 后自动使用 USearch HNSW。

#### 结果

同一 33 问评测集上：

| 方案 | Recall@5 | MRR |
|---|---:|---:|
| 旧加权混合分数 | 0.9697 | 0.8662 |
| Sparse/Dense 加权 RRF | **1.0000** | **0.9177** |

MMR 多样性重排也做过实验，但使 MRR 从 `0.9177` 降到 `0.9101` 以下，因此默认关闭。

#### pgvector 状态

- 当前线上 PostgreSQL 连接多次被服务端重置，不能确认 `pgvector` 扩展状态。
- 没有自动执行 `CREATE EXTENSION` 或修改线上表结构。
- 当前落地的是应用内缓存索引 + USearch HNSW。
- 后续可在数据库网络稳定后评估切换到 pgvector。

### 3.5 Rerank

#### 代码能力

- 新增可配置 Cross-Encoder Rerank 接口。
- 重排输入包含：
  - 文件名
  - 章节路径
  - 命中子块正文
- 默认后端为 `none`。
- 模型不可用时可自动回退原 RRF 顺序。

#### 正式实验结果

后续正式评测从 ModelScope 下载并验证了 `BAAI/bge-reranker-base`：

- 权重 1.11 GB，SHA-256 校验通过。
- CPU 本地加载和推理成功。
- `pool=20`、75 道可答题的同候选池 A/B：
  - parent FER@20：`0.3867 → 0.3867`
  - nDCG@20：`0.4485 → 0.4928`
  - 单文档题无回退
  - CPU 延迟：p50 约 `5.46s`，p95 约 `12.56s`
- 当输入候选池等于最终 `top=20` 时，重排只能改变顺序，无法提高召回集合，因此未通过“FER + nDCG 同时提升”的验收。
- 扩大到候选池 100 时存在理论上界；在 33 道有空间的题上真实 rerank 救回 6 题，折算全集约 `+8pt parent FER@20`，但扩池与 rerank 效应尚未严格分离，且 CPU 成本过高。

#### 决策

- **不把 rerank 设为默认**。
- 保留为可选能力。
- 未来具备 GPU 后，再做三臂严格 A/B：
  1. pool 20，无 rerank
  2. pool 100，无 rerank
  3. pool 100，加 rerank

### 3.6 Context 与 Grounding

#### 已实施优化

- LLM 输入使用 `parent_text` 扩展父章节上下文。
- 同一文档、同一父章节只发送一次。
- 总上下文预算：`12,000` 字符。
- 单条上下文预算：`3,000` 字符。
- UI 与引用继续展示命中子块，保持精确定位。
- Prompt 中保留原始 source ID。
- 生成 Prompt 带入最近 4 条历史，总预算 4,000 字符。
- 引用只接受真正发送给模型的 source ID。
- 无效 `[S99]`、未发送来源会自动移除。
- 无有效引用时，从实际发送上下文中补一个合法引用。
- API 返回：
  - `query_plan`
  - `context_info`
  - `citation_info`

#### 本地抽取式回答

- 无 LLM 时由原来的 Top 3 提升为最多 Top 5 去重证据。
- 相同文档、相同父章节不重复放入本地回答。
- 引用编号保持与原始检索列表一致。

---

## 四、评测体系与正式结果

### 4.1 小规模回归评测

当前 `seed_v1`：

- 12 篇文档
- 21 条问题

结果：

```text
Recall@5            = 1.0000
MRR                 = 0.9762
keyword_hit_rate    = 1.0000
citation_validity   = 1.0000
context_sources_avg = 7.67
context_chars_avg   = 1647.95
```

该数据集用于功能回归，不适合作为最终质量结论。

### 4.2 150 题正式评测 v3

正式报告位于 `evaluation/`：

- 10 篇中文论文
- 125 道核心题 + 25 道口语变体
- 分集：dev 51 / test 49 / adversarial 50
- 被测配置：BGE + BM25 + RRF、query rewrite、PRF、coverage fusion、Top K 20、rerank 关闭、`deepseek-chat`

#### 检索结果

| 指标 | strict（chunk_id） | parent_unit（生产口径） |
|---|---:|---:|
| Full Evidence Recall@20 | 0.2533 | **0.3867** |
| 单文档题 | 0.6000 | **0.7200** |
| 多跳题 | 0.0800 | **0.2200** |
| Hit@20 | 0.8667 | — |
| nDCG@20 | 0.3711 | — |
| MRR@20 | 0.3980 | — |

`parent_unit` 是当前生产主口径：生产环境开启父上下文扩展，命中块的父块文本会进入 LLM，因此相同父块单元内即视为证据送达。strict 会低估真实覆盖，尤其低估多跳题。

#### 答案质量

| 分组 | 样本数 | 正确率 | Wilson 95% CI |
|---|---:|---:|---|
| 核心可答题 | 75 | 0.6400 | 0.527–0.739 |
| 空白题正确拒答 | 50 | 0.9800 | 0.895–0.997 |
| 口语变体 | 25 | 0.7200 | 0.524–0.857 |

错误归因：

- 要点覆盖不完整：30 题
- 可回答题误拒答：4 题
- 空白题无依据作答：1 题

#### 人工校准

20 题分层校准重评后：

```text
可答题判定一致率 = 0.80
空白题判定一致率 = 1.00
相邻一致率       = 0.8315
```

按事先约定的稳健指标，校准通过。六维 QWK 为 `0.159`，由于单人校准和分数集中而失真，不用于否决或统计推断。

### 4.3 正式优化实验结论

后续 8 组零 API 实验主要价值是排除了低收益方向：

| 方向 | 结论 |
|---|---|
| K 从 20 扩大到 100 | FER@20 约 `+1.3pt`，单文档题反降，停止 |
| 词面重合度重排代理 | 收益不超过 `+1.3pt`，单文档题反降，停止 |
| 多跳查询分解 | 规则分解约 `+2pt`，理论上界约 `+6pt`，收益有限 |
| 证据位置 / 错配诊断 | 62% 的“未召回”是同文档不同块 |
| parent_unit 口径 | FER `0.2533 → 0.3867`，确认父块送达是决定性因素 |
| 字间空格清洗 | 四指标不变，停止 |
| 按小标题重新切块 | 覆盖下降，停止 |
| rerank @ pool 20 | FER 不变、nDCG 提升，但 CPU 延迟高，不设为默认 |

文档级硬缺口诊断进一步表明：

- 30 个文档级缺口里，dense 对 30/30 有正分，BM25 对 28/30 有分。
- 单路都掉出 Top 100 的只有 7/30。
- 绝大多数问题是融合、截断和同文档不同块，而不是模型完全判不相关。
- 继续单纯增加 K 或做词面重排，边际收益很低。

---

## 五、当前默认配置

```env
# Chunking
CHUNK_STRATEGY=recursive_v3
CHUNK_SIZE=700
CHUNK_OVERLAP=100

# Embedding
EMBEDDING_BACKEND=local
EMBEDDING_LOCAL_MODEL=BAAI/bge-small-zh-v1.5
EMBEDDING_LOCAL_DEVICE=cpu
EMBEDDING_QUERY_PREFIX=为这个句子生成表示以用于检索相关文章：

# Query understanding
QUERY_REWRITE_ENABLED=true
QUERY_EXPANSION_COUNT=2
QUERY_HISTORY_MESSAGES=6
QUERY_ORIGINAL_WEIGHT=2.0
QUERY_REWRITE_WEIGHT=1.5
QUERY_EXPANSION_WEIGHT=1.0
QUERY_DOMAIN_EXPANSION_ENABLED=true
QUERY_PRF_ENABLED=false
QUERY_PRF_SEED_COUNT=3
QUERY_PRF_MAX_TERMS=6
QUERY_PRF_WEIGHT=0.75
QUERY_COVERAGE_FUSION_ENABLED=true

# Retrieval
RETRIEVAL_LEXICAL_WEIGHT=1.0
RETRIEVAL_VECTOR_WEIGHT=1.5
RETRIEVAL_RRF_K=60
RETRIEVAL_MULTI_QUERY_CANDIDATES=40
RETRIEVAL_RERANK_BACKEND=none
RETRIEVAL_RERANK_MODEL=Horizon-Labs/multilingual-reranker-small
RETRIEVAL_RERANK_CANDIDATES=20

# Context
CONTEXT_EXPAND_PARENT=true
CONTEXT_MAX_CHARS=32000
CONTEXT_ITEM_MAX_CHARS=3000
GENERATION_HISTORY_MESSAGES=4
GENERATION_HISTORY_MAX_CHARS=4000
```

当前 API 默认 `top_k=8`，允许范围 `1–16`；前端当前固定发送 `top_k=8`。

---

## 六、关键提交

代码优化已合并到 `master` 并推送到远端：

```text
dc05189  feat: add structure-aware document chunking
c423e50  feat: preserve table context and document order in chunking
9d0414c  feat: add query rewriting and multi-query expansion
550153d  feat: use local BGE embeddings by default
35d4bb7  chore: show embedding source per document in reindex check
ccd3f08  feat: fuse sparse and dense retrieval with weighted RRF
2feaa80  feat: add cached ANN retrieval and optional reranking
7455bc9  feat: expand and budget parent context for LLM answers
221530b  feat: ground generation with history and citation validation
1615fe5  feat: add local query planning for follow-up recall
7d988e7  feat: improve no-llm recall with PRF and query coverage
```

后续正式评测与实验在 `codex/rag-evaluation-v2` 分支继续推进，当前最新提交：

```text
f87237f  eval: P0-2 hard-gap diagnosis + P1-3 rerank evaluation, add future steps
```

---

## 七、运维与复现

### 检查旧 Embedding

```powershell
python scripts/reindex_embeddings.py --limit 5
```

### 重建文档索引

确认 dry-run 输出后：

```powershell
python scripts/reindex_embeddings.py --apply
```

### 运行代码回归测试

```powershell
$env:USE_LOCAL_DATA='true'
.\.venv\Scripts\python.exe -m pytest -q
```

### 运行小型 Embedding / 召回评测

```powershell
python scripts/evaluate_embeddings.py --models hash,BAAI/bge-small-zh-v1.5
python scripts/evaluate_recall.py --top-k 5
```

### 查看正式评测入口

- `evaluation/EVALUATION_ROADMAP.md`
- `evaluation/FUTURE_OPTIMIZATION_STEPS.md`
- `evaluation/DELIVERY.md`
- `evaluation/results/ROUND3_SUMMARY.md`
- `evaluation/results/opt_p1_rerank/RERANK_DECISION.md`
- `evaluation/results/opt_p0_doc_miss/DIAGNOSIS_REPORT.md`

---

## 八、当前限制与后续建议

### 已确认的限制

1. 小型回归集已饱和，不能代表真实复杂语料质量。
2. 150 题正式评测核心可答题正确率只有 `0.64`，主要短板是跨文档覆盖不完整。
3. Cross-Encoder 在 `pool=20` 时不能增加召回集合，且 CPU 延迟过高。
4. 代码默认的重排模型名是轻量模型，但正式 A/B 使用的是 `BAAI/bge-reranker-base`，两者尚未统一做生产验证。
5. `pgvector` 尚未落地，当前使用应用内缓存索引和 USearch。
6. 生成阶段历史上下文与引用校验已经落地，但复杂跨文档答案的覆盖能力仍需优化。

### 建议优先级

1. **先优化 grounded Prompt 和跨文档答案生成**  
   允许“部分证据时给出有依据的部分答案并明确覆盖不足”，同时保持空白题拒答率不下降。

2. **只有在 GPU 可用时再做 rerank 三臂实验**  
   分别比较 pool 20、pool 100 无 rerank、pool 100 + rerank，避免把扩池收益误算给 rerank。

3. **扩大正式评测样本到 300+ 题**  
   重点增加跨文档和多跳题，收窄置信区间。

4. **数据库网络稳定后再评估 pgvector**  
   先确认扩展权限和版本，再设计固定维度或分模型表结构。

5. **增加第二份独立人工评分与跨语言评测**  
   用于提高统计严谨性并验证中英混合场景。

总体判断：**检索基础设施和主要调参方向已经充分探索；下一阶段最高收益在答案生成与复杂问题覆盖，而不是继续增加 K 或堆叠更多排序规则。**
