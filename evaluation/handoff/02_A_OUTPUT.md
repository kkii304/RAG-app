# A 产出说明：评测集与 gold 数据

## 1. 产出摘要

- 种子题：10
- 试点核心题：50
- 试点变体：10
- 正式核心题：300
- 正式口语变体：22
- 知识源：364 页教材 PDF
- chunk 数：657
- gold 证据：可追溯到 PDF 页码、印刷页码、原文引文和当前 chunk ID

## 2. 300 核心题分布

| 类型 | 数量 |
|---|---:|
| 单 chunk 事实 | 120 |
| 多 chunk 综合 | 120 |
| 空白/不可回答 | 60 |

多 chunk 中包含：

- 章节内多证据题。
- 跨章节综合题。

## 3. 正式数据划分

| split | 数量 | 内容 |
|---|---:|---|
| dev | 120 | 60 单 chunk + 60 多 chunk |
| test | 120 | 60 单 chunk + 60 多 chunk |
| adversarial | 60 | 空白题 |

划分按共享证据 chunk 的连通组进行。重新划分后修改了 30 行的 split，
最终 dev/test 证据 chunk 重叠为 `0`。

## 4. 难度分布

| 难度 | 数量 |
|---|---:|
| L1 | 49 |
| L2 | 110 |
| L3 | 106 |
| L4 | 35 |

## 5. 章节覆盖

核心章节和跨章节题覆盖：

- 导论：25
- 第一章：25
- 第二章：25
- 第三章：25
- 第四章：25
- 第五章：25
- 第六章：25
- 第七章：25
- 跨章节综合：40
- 跨章节/边界空白：60

## 6. 数据字段

每条 gold 核心题包含：

```json
{
  "id": "gold-s001",
  "group_id": "gold-s001",
  "split": "dev|test|adversarial",
  "task_type": "single_doc_fact|multihop|no_answer",
  "subtype": "...",
  "difficulty": "L1|L2|L3|L4",
  "chapter": "...",
  "question": "...",
  "gold_answer": "...",
  "evidence": [
    {
      "evidence_id": "...",
      "document_id": "marxism_textbook_2023",
      "pdf_page": 35,
      "printed_page": 26,
      "section": "...",
      "evidence_text": "...",
      "required": true,
      "relevance": 3,
      "chunk_ids_by_index": {
        "recursive_v3_700_100_8fd5e396f8cbb247": ["..."]
      }
    }
  ],
  "qrels": [],
  "should_abstain": false,
  "expected_behavior": "answer"
}
```

## 7. 空白题

60 道空白题要求：

- `should_abstain=true`
- `expected_behavior=state_insufficient`
- 不包含 qrels 或 gold evidence
- 正确答案应说明教材无法提供所问的具体信息

空白题辅助验证：

- BM25 从全教材召回 top-12 相关 chunk。
- 同模型判断是否存在足以直接回答的事实。
- 结果：60/60 未找到答案。
- 仍需人工抽查确认。

## 8. 口语变体

- 数量：22。
- 每个 seed 2–3 条。
- 风格：`colloquial_v2`。
- 包含“为啥、是啥、到底、什么东西、告诉我、有没有”等自然问法。
- 与原题相似度均低于 0.85。
- 单独统计，不混入核心 300 题正确率。

示例：

```text
gold-var-008
告诉我检验真理靠的是什么东西，逻辑证明能取代实践吗？
```

## 9. 审计结果

- 题目 ID 唯一。
- 规范化问题无重复。
- 可回答题均有 qrels 和 evidence。
- 每条 evidence 引文均能在对应 chunk 中找到。
- 多 chunk 题至少使用两个有效 chunk。
- 无答案直接出现在问题中的明显泄漏。
- 空白题均无 evidence/qrels。
- 变体来源和 split 与 seed 一致。
- 数据集 Schema 校验通过。

## 10. 关键文件

目录：`evaluation/datasets/marxism_v1/`

| 文件 | 说明 |
|---|---|
| `gold_300.jsonl` | 冻结的正式 300 题 |
| `gold_variants_20_30.jsonl` | 冻结的 22 个变体 |
| `gold_300_approval.json` | 业务批准记录 |
| `gold_300_audit.json` | 候选集自动审计 |
| `gold_300_manifest.json` | 生成清单 |
| `split_manifest.json` | 冻结 split、test ID、chunk 和哈希 |
| `test_freeze_manifest.json` | test 冻结清单 |
| `gold_300_review_single.md` | 120 单 chunk 审核文档 |
| `gold_300_review_multi.md` | 120 多 chunk 审核文档 |
| `gold_300_review_blank.md` | 60 空白题审核文档 |
| `pilot_50_review.md` | 50 题试点审核文档 |

## 11. 哈希

冻结 gold：

```text
c1efd2dc3459158b1723213b1771d243e6d670af55e7d020e1a2a605490a7ffb
```

冻结变体：

```text
a35755ec1d21026054cf66a648af7e3815f3162b0c98d8dae0f7c82531db91bf
```

注意：`gold_300_audit.json` 中的 hash 对应候选集版本；最终冻结版本以
`gold_300.jsonl` 和 `gold_300_approval.json` 中的 hash 为准。

## 12. 使用限制

- A 产出可以用于评分和检索分析。
- 不允许新评测智能体根据 B 回答修改 gold。
- 如发现 gold 错误，应升级数据版本，不得直接覆盖冻结文件。
