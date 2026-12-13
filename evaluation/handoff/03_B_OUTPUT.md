# B 产出说明：真实 RAG 运行结果

## 1. 产出摘要

- 输入：300 核心盲化题 + 22 变体 = 322 题
- 输出：322/322
- 失败：0
- 输出 ID 缺失：0
- 输出 ID 多余：0
- B 阶段已完成并冻结
- C 阶段未开始

## 2. B 使用的真实 RAG 配置

| 参数 | 值 |
|---|---|
| Embedding | `BAAI/bge-small-zh-v1.5` |
| Embedding source | `local:BAAI/bge-small-zh-v1.5:e21e4a97` |
| 检索方式 | BM25 + Dense + RRF |
| lexical weight | 1.0 |
| vector weight | 1.5 |
| query rewrite | 开启 |
| PRF | 开启 |
| coverage fusion | 开启 |
| reranker | 关闭 |
| top-K | 20 |
| chunk 数 | 657 |
| 索引版本 | `recursive_v3_700_100_8fd5e396f8cbb247` |
| 生成模型 | `deepseek-chat` |
| 生成温度 | 0.0 |
| strict grounded | true |

## 3. top-K 选择

dev 集 FullEvidenceRecall：

| K | FullEvidenceRecall |
|---:|---:|
| 1 | 43.33% |
| 3 | 69.17% |
| 5 | 80.00% |
| 8 | 84.17% |
| 10 | 86.67% |
| 20 | 92.50% |

最终选择 `K=20`。

注意：top-K 选择使用关闭 query rewrite、PRF 和 coverage fusion 的基础
检索配置；B 正式运行开启了这些模块。因此该 K 是基于基础召回能力冻结，
而不是对 B 正式管线重新调参。

## 4. B 严格生成 Prompt

Prompt SHA-256：

```text
0cd7aac8fab743ea2a78c10a037664630badaafdd63f3bce06a428bab37aeddf
```

Prompt 内容：

```text
你是 RAG 评测中的答案生成器。只能依据 <evidence> 中提供的事实回答。

规则：
1. 不得使用模型固有知识补充教材事实。
2. 每个关键事实后标注对应引用，如 [S1]。
3. 证据不足时，明确回答“知识源无法回答”，并说明缺少什么信息。
4. 不得猜测年份、数量、人物、比例或结论。
5. 回答直接、简洁、完整，不输出推理过程。
6. 使用与问题相同的语言。
```

B 不读取：

- gold answer
- gold evidence
- should_abstain
- task type
- difficulty
- variant source

## 5. 检索评测结果

240 道可回答核心题：

| 指标 | 结果 |
|---|---:|
| Hit@5 | 93.33% |
| Hit@10 | 98.75% |
| Hit@20 | 99.17% |
| RequiredChunkRecall@20 | 94.79% |
| FullEvidenceRecall@20 | 90.42% |
| MRR@10 | 79.97% |
| nDCG@20 | 79.22% |

dev：

- FullEvidenceRecall@20：90.00%
- RequiredChunkRecall@20：94.58%

test：

- FullEvidenceRecall@20：90.83%
- RequiredChunkRecall@20：95.00%

单 chunk：

- FullEvidenceRecall@20：99.17%
- nDCG@10：85.24%

多 chunk：

- FullEvidenceRecall@20：81.67%
- nDCG@10：71.09%

关键发现：多 chunk 题几乎总能命中部分证据，但只有 81.67% 能召回全部
必需证据。

## 6. 运行汇总

- 输出完成：322
- 失败：0
- 平均单题端到端延迟：约 2017.5 ms
- 生成模式：严格证据生成
- 引用经过编号有效性过滤

`elapsed_seconds` 是最后一次补跑会话的耗时，不是完整 322 题首次运行总耗时。

## 7. B 输出字段

每行至少包含：

```json
{
  "id": "gold-s001",
  "question": "...",
  "answer": "...",
  "model": "deepseek-chat",
  "strict_grounded": true,
  "query_plan": {},
  "retrieved": [],
  "citations": [],
  "citation_info": {},
  "context_info": {},
  "warning": "",
  "latency_ms": 0
}
```

`retrieved` 中每条证据包含：

- chunk ID
- document ID
- 文档名
- PDF 页码
- location
- 检索分数
- chunk 原文

## 8. 关键文件

目录：`evaluation/results/gold_v1_b/`

| 文件 | 说明 |
|---|---|
| `rag_outputs.jsonl` | 322 条完整 B 输出 |
| `config.json` | B 冻结配置 |
| `run_summary.json` | 完成数和延迟 |
| `retrieval_metrics.json` | 检索指标 |
| `b_handoff_manifest.json` | B 交付清单和哈希 |

## 9. 哈希

```text
gold_300:
c1efd2dc3459158b1723213b1771d243e6d670af55e7d020e1a2a605490a7ffb

variants:
a35755ec1d21026054cf66a648af7e3815f3162b0c98d8dae0f7c82531db91bf

rag_outputs:
5fb9de6df8ac692a399387ae1678d7cad87cc4ce5b097a94cd1400abb4160b21

config:
d9ae0a9aa5f1facc054c9164556b6e5f81d9e9e15670f2823cf12355ad55d53b

retrieval_metrics:
215abb8f46902c77e3c6879460d85e319b588981eebd428820d9be9839dabebb
```

## 10. C 阶段注意事项

- 不得修改 `rag_outputs.jsonl`。
- 不得重新运行 B 覆盖原输出。
- C 必须隐藏 `model`、B prompt、配置名称和版本身份。
- C 必须使用用户更换后的新模型。
- C 只读取 gold、检索上下文、B 答案、引用和 rubric。
- 空白题不得计算普通四维平均分。
