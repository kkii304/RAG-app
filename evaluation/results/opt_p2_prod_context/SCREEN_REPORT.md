# P2 步骤 1 初筛报告：生产送模上下文预算 A/B（12000 vs 32000）

- 日期：2026-12-18
- 分支 / 工作区：`codex/rag-optimization-p2-work`（隔离 worktree `D:/知识库项目-p2`，基于 Step 0 `016966e`）
- 脚本：`evaluation/scripts/opt_p2_prod_context_ab.py`、`opt_p2_prod_context_blind.py`、`opt_p2_prod_context_judge.py`、`opt_p2_prod_context_summary.py`
- 结果目录：`evaluation/results/opt_p2_prod_context/`
  - 初筛 1（`max_tokens=900`，脚本默认值=生产硬编码）：`arm_A_12000/`、`arm_B_32000/`、`blind_packet.json`、`judgments.json`、`screen_results.json`
  - 初筛 2（`max_tokens=2000`，协议修正）：`screen_mt2000/`
  - 截断统计汇总：`output_cap_summary.json`
- 外部 API：deepseek-chat（付费），两轮初筛各 96 次调用（48 题 × 2 臂），均 0 错误

## 一、设计（一次只改一个变量）

- 复用冻结 `gold_v3_b_150/rag_outputs.jsonl` 的检索结果（`retrieved` + `query_plan.standalone_query`），**只重跑生成段**。
- 用真实 `app.context_builder.build_llm_context` 构造送模上下文，生产 `app.llm.SYSTEM_PROMPT`（sha256 前 8 位 `773872df`）+ 生产 `build_payload` 消息格式（`<source>` + `<question>`），temperature 0.1。
- 唯一变量：`context_max_chars` —— 臂 A = 12000（生产现状），臂 B = 32000（top20 父块基本全送达）。
- 样本：dev 可答题 38（单文档 13 + 多跳 25）+ 10 道空白题（复用 P1-4 同样本），共 48 题/臂。
- 盲评：R1/R2 随机隐藏版本标签（`random.Random(20261218)`），独立子代理按 `scoring_rubric_v3.md` 逐要点盲判（hit=1 / partial=0.5 / miss=0；coverage=均值；verdict：refusal / ≥0.85 correct / ≥0.5 partially_correct）。s004/s008 要点使用 `gold_v3_corrections.json` 修正版；空白题拒答按关键词机械判定。
- 验收门（沿用计划）：core strict 正确率升、多跳正确率升、多跳覆盖率升、单文档不回退、空白拒答 ≥0.98。

## 二、关键发现：生产 `max_tokens=900` 截断导致初筛 1 失效

### 2.1 原始探测（gold3-s001，同一 payload 直接 POST）

| max_tokens | finish_reason | completion_tokens | content 长度 | 结尾 |
|---:|---|---:|---:|---|
| 900（生产硬编码） | `length` | 900 | 1645 | 句中截断（`……属于同一`） |
| 2000 | `stop` | 1246 | 2277 | 完整收束（`……故不作进一步展开。`） |

`app/llm.py` 的 `generate_with_llm`（130–131 行）与 `stream_with_llm` 硬编码 `max_tokens=900`，且 `_post_chat_payload` 忽略 `finish_reason`，截断对调用方不可见。冻结 B 用旧评测提示词答案平均 524 字，只有 11/150 尾句截断，掩盖了该问题；生产 `SYSTEM_PROMPT`（逐条覆盖、纯文本分点）下答案显著更长。

### 2.2 初筛 1（max_tokens=900）证据

- 可答题中句末无终止符：A 29/38（76.3%）、B 33/38（86.8%）；
- 盲评子代理在多题（如 m021、m007、s005）观察到要点因句中被截断而缺失；
- 盲评结果：

| 指标（dev 38 可答） | A 12000 | B 32000 |
|---|---:|---:|
| 总体 strict correct | 0.6316 | 0.6053 |
| 总体 mean coverage | 0.8531 | 0.8816 |
| 多跳 strict / coverage | 0.5600 / 0.8267 | 0.6400 / 0.8767 |
| 单文档 strict / coverage | 0.7692 / 0.9038 | 0.5385 / 0.8910 |
| 空白拒答（10 题） | 10/10 | 10/10 |

验收 `passed=false`（总体 strict 下降、单文档 coverage 回退）。但该结果被两臂不同步的截断长度污染（32000 预算上下文更长 → 答案更长 → 截断更重），**不能作为预算结论**，转入修正协议的初筛 2。

### 2.3 初筛 2（max_tokens=2000，唯一协议修正）

两臂统一 `max_tokens=2000`（脚本 `--subdir screen_mt2000 --max-tokens 2000`，其余完全相同）：

| 项目 | A 12000 | B 32000 |
|---|---:|---:|
| 记录数 / 错误 | 48 / 0 | 48 / 0 |
| finish_reason stop / length | 45 / 3 | 42 / 6 |
| 可答题 completion_tokens 均值 | 1044.7 | 1182.6 |
| completion_tokens > 900 的题数 | 31/48 | 33/48 |
| 可答题句末无终止符 | 2/38 | 6/38 |
| 空白拒答 | 10/10 | 10/10 |

> 也就是说，在生产 `max_tokens=900` 下，约 65%–69% 的答案会被截断；`max_tokens=2000` 把截断从「普遍」降到「个别」（A 3 题：m003/m007/m021；B 6 题：m005/m007/m009/s011/m021/m029，均在 2000 处 `length`，m007/m021 两臂都超限）。prompt 缓存命中良好（A 平均 prompt 8332 tokens 中 8141 为 cache hit；B 17541 中 17347 为 cache hit）。

### 2.4 初筛 2 盲评结果（通过）

| 指标（dev 38 可答） | A 12000 | B 32000 | 变化 |
|---|---:|---:|---:|
| 总体 strict correct | 0.7105 (27/38) | **0.8158 (31/38)** | **+10.53pt** |
| 总体 mean coverage | 0.8882 | **0.9364** | **+4.82pt** |
| 多跳 strict | 0.6800 (17/25) | **0.8000 (20/25)** | **+12.00pt** |
| 多跳 mean coverage | 0.8833 | **0.9233** | +4.00pt |
| 单文档 strict | 0.7692 (10/13) | **0.8462 (11/13)** | +7.69pt |
| 单文档 mean coverage | 0.8974 | **0.9615** | +6.41pt |
| 空白拒答（10 题） | 10/10 (1.0) | 10/10 (1.0) | 持平 |

逐题配对：
- B 新进 correct（A 非 correct）：`gold3-s003`（0.25→1.0）、`gold3-s023`（0.75→1.0）、`gold3-m021`（0.75→1.0）、`gold3-m047`（0.75→1.0）、`gold3-m049`（0.75→1.0），共 5 题；
- A 独有 correct：`gold3-s001`（B 0.8333，1 个要点 partial），1 题；
- 另有 `gold3-m015`（A 0.5→B 0.25）、`gold3-m011`（A 0.1667→B 0.6667）等 coverage 变化。

### 2.5 输出上限效应（同一预算、仅改 max_tokens）

| 臂 / 上限 | 总体 strict | 总体 coverage | 多跳 strict | 单文档 strict |
|---|---:|---:|---:|---:|
| A 12000 @900 | 0.6316 | 0.8531 | 0.5600 | 0.7692 |
| A 12000 @2000 | 0.7105 | 0.8882 | 0.6800 | 0.7692 |
| B 32000 @900 | 0.6053 | 0.8816 | 0.6400 | 0.5385 |
| B 32000 @2000 | **0.8158** | **0.9364** | **0.8000** | **0.8462** |

- 仅把输出上限从 900 提到 2000：A strict +7.89pt / coverage +3.51pt；B strict +21.05pt / coverage +5.48pt。
- 在足够输出上限下，32000 预算相对 12000 再 +10.53pt strict / +4.82pt coverage。

## 三、结论与建议

1. **生产缺陷（高优先级候选）**：`max_tokens=900` 在现网 `SYSTEM_PROMPT` + 父块送模下截断约 2/3 的答案，且 `_post_chat_payload` 不检查 `finish_reason`；仅提高上限在 dev 上即可带来 +8～21pt strict 正确率。建议生产将 `generate_with_llm`/`stream_with_llm` 的 `max_tokens` 提到 2000（或至少 2000–2500；2000 下残余截断 A 3/48、B 6/48），并在 `finish_reason=="length"` 时可观测/告警。**是否改生产 `app/llm.py` 待用户确认**，本轮未动生产代码。
2. **上下文预算（`CONTEXT_MAX_CHARS`）**：在合理输出上限（2000）下，32000 相对 12000 使 dev 38 可答题 strict +10.53pt、coverage +4.82pt，多跳/单文档均升，空白拒答保持 10/10，**初筛全部验收门通过**（`passed=true`）。代价：输入 prompt 从平均 8.3k tokens 升到 17.5k tokens（约 2.1 倍，cache hit 后成本增量有限）。
3. **下一步**：按计划进入全量 150 题双臂（`full_mt2000/`，同为 `max_tokens=2000`，含 125 核心 + 25 变体，其中 100 可答 + 50 空白）；全量盲评后再做最终验收与生产参数建议。
4. **局限**：初筛仅 dev 38 可答 + 10 空白；单一盲评员（rubric_v3 逐要点）；生成温度为 0.1 的单轮采样；残余截断（2000 上限）在 m003/m005/m007/m009/s011/m021/m029 上仍存在，可能低估上限收益；盲评员注明残余截断未造成要点误判。

## 四、全量 150 题续跑状态（阻塞：DeepSeek 余额不足）

- 初筛 2 通过后已启动 `full_mt2000/`（`--set full --subdir full_mt2000 --max-tokens 2000`，150 题 × 2 臂，含 125 核心 + 25 变体）。
- A 臂完成 71/150（可答 51 + 空白 20，finish_reason stop 64 / length 7，空白拒答 20/20）后，自 `gold3-m027` 起连续 3 次返回 **HTTP 402 `Insufficient Balance`**，脚本按约定自动停止；B 臂 0/150（同样 402）。
- 已完成部分已缓存（`full_mt2000/arm_A_12000/cache/` 71 条、`outputs_A.jsonl` 71 条），**无 A/B 对比结论**；`meta_A.json`/`meta_B.json` 记录了错误详情（已脱敏）。
- 续跑（充值后同命令，自动跳过缓存）：
  ```bash
  ZHIHUI_ENV_FILE="D:/知识库项目/.env" DATA_DIR="D:/知识库项目/data" \
    "D:/知识库项目/.venv/Scripts/python.exe" evaluation/scripts/opt_p2_prod_context_ab.py \
    --arms A,B --set full --subdir full_mt2000 --max-tokens 2000
  ```
- 续跑完成后：`opt_p2_prod_context_blind.py --subdir full_mt2000 --chunks 5` → 5 个盲评子代理并行判 100 可答题（`judgments_parts/`）→ `opt_p2_prod_context_judge.py --subdir full_mt2000 --out-name full_results.json` → `opt_p2_prod_context_summary.py` 生成全量汇总并写 `FULL_REPORT.md`。
