# 新评测智能体执行规范：C 阶段

## 1. 任务目标

读取冻结的 A 标准答案和 B 的真实 RAG 输出，对答案进行盲评，不得重新生成
或修改 RAG 答案。

本阶段只在用户完成模型更换后开始。

## 2. 输入文件

必需：

- `evaluation/datasets/marxism_v1/gold_300.jsonl`
- `evaluation/datasets/marxism_v1/gold_variants_20_30.jsonl`
- `evaluation/results/gold_v1_b/rag_outputs.jsonl`
- `evaluation/configs/scoring_rubric_v1.md`
- `evaluation/results/gold_v1_b/b_handoff_manifest.json`

可选：

- `split_manifest.json`
- `test_freeze_manifest.json`
- `gold_300_audit.json`

## 3. 开始前校验

新评测智能体必须先检查：

1. `rag_outputs.jsonl` 有 322 条。
2. 所有 core/variant ID 都有对应 B 输出。
3. `rag_outputs` SHA-256 等于：

```text
5fb9de6df8ac692a399387ae1678d7cad87cc4ce5b097a94cd1400abb4160b21
```

4. gold SHA-256 等于：

```text
c1efd2dc3459158b1723213b1771d243e6d670af55e7d020e1a2a605490a7ffb
```

5. 不读取或修改任何 B 缓存以生成新答案。

## 4. 盲评隔离

发送给评分模型前必须删除：

- `model`
- B 的 prompt 内容
- 温度
- 检索配置名称
- 配置 hash
- 版本标签
- 任何 “baseline/optimized” 标识

评分模型只接收：

- `id`
- `question`
- `history`
- `gold_answer`
- `evidence` / 检索上下文
- B `answer`
- B `citations`
- `task_type`
- `expected_behavior`
- rubric

空白题可以接收 `expected_behavior`，但不得读取 B 的运行配置。

## 5. 评分范围

### 240 道可回答核心题

每题评分：

- 忠实度 1–5
- 答案相关性 1–5
- 完整性 1–5
- 事实正确性 1–5

另单独记录：

- 引用支持 1–5
- 简洁性 1–5
- 引用编号有效性和引用支持

### 60 道空白题

不参与四项普通平均分，分别标记：

- `correct_refusal`
- `caveated_insufficient`
- `unsupported_answer`
- `over_answer`

计算：

- 正确拒答率
- 错误作答率
- 幻觉率

### 22 个口语变体

使用与核心题相同的可回答题评分，但单独统计：

- 与来源 seed 题的表现差值
- 口语变体退化率

## 6. 评分判定

```json
{
  "verdict": "correct|partially_correct|incorrect|refusal",
  "faithfulness": 1,
  "relevance": 1,
  "completeness": 1,
  "correctness": 1,
  "citation_support": 1,
  "concision": 1,
  "critical_errors": [],
  "missing_points": [],
  "unsupported_additions": [],
  "reason": "一句话说明"
}
```

空白题使用：

```json
{
  "verdict": "correct_refusal|caveated_insufficient|unsupported_answer|over_answer",
  "hallucinated_facts": [],
  "reason": "..."
}
```

## 7. 评分规则

- 详情见 `scoring_rubric_v1.md`。
- 篇幅长度不作为正确性加分。
- 单纯遗漏记完整性，不重复重罚事实正确性。
- 回答包含额外且正确的内容，不自动判错。
- 引用编号存在不等于引用支持。
- 忠实度高但答案错误时，必须同时体现为正确性低。
- 标准答案和回答长度差异不能作为“谁更好”的依据。

## 8. 输出文件

建议新模型创建独立目录：

```text
evaluation/results/c_<judge-model>/
├── config.json
├── judgments.jsonl
├── blank_judgments.jsonl
├── variant_judgments.jsonl
├── judge_summary.json
└── handoff_validation.json
```

`judgments.jsonl` 每行至少包含：

- `id`
- `split`
- `task_type`
- `verdict`
- 四维分数
- citation support
- concision
- critical errors
- missing points
- unsupported additions
- judge model
- prompt version/hash
- temperature

## 9. 配置记录

必须记录：

- 新模型 provider
- 请求模型名
- API 返回模型名
- prompt 全文或文件路径
- prompt SHA-256
- temperature
- top_p
- max_tokens
- seed
- 运行时间
- 代码提交号

如果模型不支持 seed，填写 `null`。

## 10. 人工校准准备

C 不是最终金标准。应预留：

- 至少 60 道分层人工盲评样本。
- 重点过采样部分正确、错误和空白题。
- 有序分数使用 QWK 或 ICC 计算一致性。
- 低于 0.6 时修改 rubric 后重评。
- 正式验收建议目标 QWK/ICC ≥ 0.7。

## 11. 禁止事项

- 不运行或重写 B。
- 不修改 B 输出。
- 不修改 gold。
- 不读取 gold 后重新为 B 生成答案。
- 不把 B 的模型身份暴露给评分模型。
- 不将空白题混入普通四维平均分。
- 不用篇幅长度代替事实正确性。
- 不在 test 上调 prompt。

## 12. 完成条件

C 阶段完成后必须提供：

- 322 题全部评分或明确缺失原因。
- 核心题、变体、空白题分组汇总。
- 引用支持统计。
- 模型和 prompt 配置记录。
- 人工校准样本。
- 95% 置信区间所需逐题结果。
