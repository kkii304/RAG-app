# 数据集规范

## 目录

```text
<dataset-name>/
├── dataset.json
├── corpus_manifest.jsonl
├── queries.jsonl
└── documents/
```

`corpus_root` 可以指向数据集目录内的 `documents`，也可以指向已授权的
外部知识源目录。

## `dataset.json`

必填字段：

- `schema_version`：当前为 `1`。
- `name`：数据集名称。
- `language`：例如 `zh-CN`。
- `corpus_manifest`：知识源清单文件名。
- `queries`：问题文件名。
- `corpus_root`：相对数据集目录的知识源根目录。
- `splits`：本数据集使用的划分。
- `confidentiality`：`public`、`internal` 或 `restricted`。

## `corpus_manifest.jsonl`

每行一份文档，必填字段：

```json
{
  "id": "travel_policy_2026",
  "path": "travel_policy_2026.md",
  "format": "markdown",
  "title": "2026 差旅制度",
  "tenant_ids": ["tenant-demo"]
}
```

建议补充 `version`、`effective_date`、`classification`、`sha256` 和
`notes`。同一事实的新旧版本必须使用不同 ID。

## `queries.jsonl`

每行一个问题，必填字段：

```json
{
  "id": "q001",
  "split": "test",
  "task_type": "single_doc_fact",
  "question": "2026 年上海住宿标准是多少？",
  "tenant_id": "tenant-demo",
  "allowed_document_ids": ["travel_policy_2026"],
  "qrels": [
    {
      "document_id": "travel_policy_2026",
      "section": "住宿标准",
      "grade": 2
    }
  ],
  "evidence_spans": ["上海（一线城市）每晚上限 650 元"],
  "gold_answer": "每晚 650 元",
  "acceptable_answers": ["650 元/晚", "每晚 650 元"],
  "should_abstain": false,
  "citations_required": true
}
```

## qrels 等级

- `3`：直接回答问题的唯一核心证据。
- `2`：必要证据，缺少后答案不完整。
- `1`：有帮助但非必需。
- `0`：相关但不支持当前答案，或明确为干扰项。

多文档、多跳和比较题应给出所有必要证据。页码从 `1` 开始；无法确定页码
时填 `null`，但应尽量提供章节或稳定字符区间。

## 标注要求

- 标准答案只能来自知识源，不能来自标注者记忆。
- 同一事实的多个表达放入 `acceptable_answers`。
- 资料不足、权限不足或问题超出范围时设置 `should_abstain=true`。
- 禁止把测试问题或答案写回被评测知识库。
- 正式测试集冻结后，任何修改都必须升级数据版本。
