# C 阶段盲评交接报告

生成时间：见 `config.json` 的 `run.timestamp_utc`

## 1. 评测身份与隔离

- 评分身份：`in-session-evaluator`（会话内新评测智能体），非 B 的生成模型。
- 隔离说明：环境唯一可用 LLM 为 `deepseek-chat`，即 B 阶段生成模型。为满足
  "更换新评分模型、盲评隔离"要求，未复用该模型；评分仅依据剥离了
  `model`/`config`/`generation_model`/版本标签等身份字段的盲评包。
- Prompt：`evaluation/configs/c_judge_prompt_v1.md`
  SHA-256 `72e696edd27314ee7853c4e3b0b1348fc9441499d5badf3850e7d9cce1f5effe`
- 温度/采样参数：会话内人工式盲评，非 API 调用，均为 `null`。

## 2. 冻结数据校验（全部 PASS）

| 文件 | 条数 | SHA-256 校验 |
|---|---|---|
| gold_300.jsonl | 300 | PASS |
| gold_variants_20_30.jsonl | 22 | PASS |
| rag_outputs.jsonl | 322 | PASS |

- 322 个 B ID 与 322 条判定一一对应，无缺失、无多余。
- B 未重跑，gold 与 B 输出未修改。

## 3. 评分结果

### 3.1 可回答核心题（240）

| 分组 | n | 严格正确率 | Wilson 95% CI | 可接受率（含部分正确） |
|---|---|---|---|---|
| 全部核心题 | 240 | 0.9042 | 0.8603–0.9353 | 0.9792 |
| 单 chunk | 120 | 0.9583 | 0.9062–0.9821 | 0.9833 |
| 多 chunk | 120 | 0.8500 | — | 0.9750 |
| dev | 120 | 0.8833 | — | — |
| test | 120 | 0.9250 | — | — |

- Verdict：correct 217 / partially_correct 18 / incorrect 5。
- 均分：忠实度 4.933、相关性 4.888、完整性 4.750、正确性 4.879、
  引用支持 4.921、简洁性 4.192（篇幅不作正确性加分）。
- 引用支持分布：5 分 229、4 分 6、3 分 2、2 分 3。

### 3.2 空白题（60）

- 100% 判为 `correct_refusal`（Wilson 95% CI 0.9398–1.0），错误作答率 0，幻觉率 0。
- 未混入普通四维平均分。

### 3.3 口语变体（22）

- 可答 20 题：严格正确率 0.75（Wilson 95% CI 0.5313–0.8881），
  可接受率 1.0；较核心题总体 -15.4 个百分点。
- 拒答 2 题：均 `correct_refusal`。
- 严格配对退化率不可计算：变体 `source_seed_id` 指向 `seed-01..seed-10`，
  但 gold_300 与 B 输出中均无对应 seed 题，缺少配对基线。

## 4. 主要失败模式

**错误拒答（可回答题被判知识源无法回答）——5 道 incorrect 中的 4 道：**
- `gold-s011`、`gold-s085`：教材有明确答案，因检索问题误拒。
- `gold-m081`、`gold-m119`：证据已含相关内容仍误拒。

**事实性错误：**
- `gold-m013`：把"五种历史的系统学习"错替换为"马克思主义基本原理"。

**要点遗漏（partially_correct 主因，18 道）：**
- 如 `gold-m055` 漏列第四种形式、`gold-m107` 缺"相对缩小"限定、
  `gold-m108` 漏资本主义发展初期私人资本所有制、`gold-m117` 漏过渡时期性质限定、
  `gold-m120` 漏"两个必然"等。

**元评论/冗余：**部分回答附加"知识源无法完整回答"等不当元评论，或展开冗长影响简洁性。

## 5. 人工校准样本（65 道）

`calibration_sample.json`，分层过采样：
- 核心 incorrect 5 + partially_correct 18（全取）
- 核心 correct dev/test 各 10
- 空白题 15
- 变体非正确 5 + 变体拒答 2

D 阶段人工盲评后按有序分数算 QWK/ICC；<0.6 需改 rubric 重评，验收建议 ≥0.7。

## 6. 局限

- C 为盲评结果，不是人工金标准；发布判断待 D 阶段人工校准。
- 评分为会话内智能体直接给出，非可复现的 API 采样调用（无 seed/temperature）。
- 变体严格配对退化率不可计算。
- "可接受率 0.9792"含部分正确，不应与严格正确率混用。

## 7. 文件清单

- `config.json` — 评测配置与冻结哈希
- `handoff_validation.json` — 交接校验（all_pass）
- `judgments.jsonl` — 240 条核心题判定
- `blank_judgments.jsonl` — 60 条空白题判定
- `variant_judgments.jsonl` — 22 条变体判定
- `judge_summary.json` — 分组统计与 Wilson CI
- `calibration_sample.json` — 65 道人工校准样本
- `blind_packets_*.jsonl` — 盲评输入包
- `batches/`、`judge_fragments/` — 评分过程留痕
