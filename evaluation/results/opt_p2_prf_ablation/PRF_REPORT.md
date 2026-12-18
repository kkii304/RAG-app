# P2 步骤 2：PRF 扩展消融报告（零 API）

- 日期：2026-12-18
- 分支：`codex/rag-optimization-p2`（实际工作在隔离 worktree 的分支 `codex/rag-optimization-p2-work`，基于 Step 0 提交 `016966e`）
- 脚本：`evaluation/scripts/opt_p2_prf_ablation.py`
- 结果数据：`prf_ablation.json`、`top20_prod_prf.jsonl`、`top20_no_prf.jsonl`
- 外部 API：**零**（本地 BGE-small-zh-v1.5 + BM25 + RRF 重放；未调用 deepseek）

## 一、背景

生产 `QUERY_PRF_ENABLED=true`：`app.answering.prepare_answer_context` 在 `build_query_plan`（原始问题 + standalone + 2 条 LLM 扩展）之后，用首查询 top3 结果经 `build_prf_query` 生成第 3 条扩展 query 参与 RRF（权重 0.75）。由于 PDF 字间空格碎片词，这条 PRF query 常混入噪声词（如 `... 思看 家与 系时 与市 尔看 导致`），且该开关从未做过消融。

## 二、方法（一次只改一个变量）

- 复用冻结 `rag_outputs.jsonl` 的 `query_plan`（`original_query` / `standalone_query` / `expansions`，其中 `expansions[-1]` 即 PRF query），不调用 LLM 重写。
- 重放与 `prepare_answer_context` 完全一致的合并/覆盖融合流程（rerank backend=none，coverage fusion 开）：
  - 臂 `prod_prf`（现状）：原始 + 2 条 LLM 扩展（按权重 2.0 / 1.0）合并后，再追加 PRF query（权重 0.75）；coverage_ids 取扩展 query 的首位结果。
  - 臂 `no_prf`：去掉 PRF query，其余 query/权重/coverage 规则完全不变。
- 评测集：75 道核心可答题（25 单文档 + 50 多跳）。
- 内部校验（证明重放可信、归因干净）：
  - `prod_prf` 重放与冻结 `retrieved` top20 **exact set 75/75、top10 前缀 75/75**；
  - 复算 `build_prf_query` 与冻结 `expansions[-1]` **75/75 一致**。

## 三、结果

| 指标（核心 75 题） | prod_prf（现状） | no_prf | 变化 |
|---|---:|---:|---:|
| strict FER@20 | 0.2533 | **0.2800** | +2.67pt |
| **parent_unit FER@20（主指标）** | 0.3867 | **0.4267** | **+4.00pt** |
| parent_required_recall@20 | 0.6800 | 0.6978 | +1.78pt |
| required_chunk_recall@20 | 0.5467 | 0.5489 | +0.22pt |
| Hit@20 | 0.8667 | 0.8533 | -1.33pt |
| nDCG@20 | 0.3711 | 0.3710 | -0.01pt |
| MRR@20 | 0.4054 | 0.3983 | -0.71pt |
| delivered FER@12000（生产预算） | 0.2533 | 0.2667 | +1.33pt |
| delivered soft@12000 | 0.5111 | 0.5000 | -1.11pt |
| delivered FER@32000（父块全送达） | 0.3867 | 0.4000 | +1.33pt |
| delivered soft@32000 | 0.6800 | 0.6889 | +0.89pt |
| 预算丢弃 required 单元数（@12000） | 34 | 39 | +5 |
| top20 未召回 required 单元数 | 67 | 64 | -3 |

分组：

| 分组 | prod_prf | no_prf |
|---|---:|---:|
| single_doc parent FER@20 | 0.7200 | 0.7600 |
| multihop parent FER@20 | 0.2200 | 0.2600 |
| single_doc delivered FER@12000 | 0.6000 | 0.6000 |
| multihop delivered FER@12000 | 0.0800 | 0.1000 |
| single_doc delivered soft@12000 | 0.7133 | 0.7133 |
| multihop delivered soft@12000 | 0.4100 | 0.3933 |

逐题配对变化：

- `parent_unit FER@20`：no_prf 新命中 `gold3-m015 / m033 / m034 / s003`，丢失 `gold3-m043`（净 +3 题）。
- `delivered FER@12000`：新命中 `gold3-m031`，无丢失（净 +1 题）。
- `delivered FER@32000`：新命中 `gold3-m015 / s003`，丢失 `gold3-m043`（净 +1 题）。

## 四、结论与建议

1. **去掉含字间空格碎片的 PRF query 对主指标有正收益**：parent_unit FER@20 +4.00pt（4 得 1 失）、strict FER@20 +2.67pt，且重放与冻结产物 75/75 逐题一致，归因干净；单文档与多跳两分组都为正。
2. **排序类指标基本不变/微降**（Hit -1.33pt、nDCG 持平、MRR -0.71pt）：PRF 主要影响「证据齐全度」而非首位命中。
3. **生产 12000 预算会吞掉一部分召回收益**：delivered FER@12000 仅 +1.33pt、soft 反而 -1.11pt（预算丢弃 34→39，新增命中的必需单元多在 top20 尾部被截掉）；在 32000 预算下 delivered FER +1.33pt、soft +0.89pt。
4. **结论与落地**：`QUERY_PRF_ENABLED=false` 为零成本改进（主指标 +4pt）；**2026-12-19 已落地**（`.env` 及 `app/config.py` 默认值 `False`），并与预算扩容（`CONTEXT_MAX_CHARS=32000`）叠加。端到端答案质量未做全量复跑（Step 1 仅 dev 初筛）。
5. **局限**：仅核心 75 题、单轮确定性离线重放、无答案质量端到端验证；`Hit@20` 微降属可接受权衡。
