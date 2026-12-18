# RAG Evaluation Workspace

这个目录用于存放 RAG 的正式评测规范、数据集、运行配置和报告。现有
`evals/` 目录保留为历史冒烟基线，不作为正式发布依据。

## 目录结构

```text
evaluation/
├── README.md
├── EXECUTION_PLAN.md               # 当前正式执行流程
├── PLAN.md                         # 初版流程，保留用于审计
├── handoff/                        # 新智能体交接文档
├── configs/
│   └── baseline.json               # 基线、实验组和发布门槛
├── datasets/
│   ├── README.md                   # 标注规范
│   ├── schema.json                 # 数据集 JSON Schema
│   ├── template/                   # 可直接校验的样例
│   └── <dataset-name>/             # 每个正式数据集一个目录
├── scripts/
│   ├── validate_dataset.py         # 零依赖数据校验器
│   ├── run_smoke.py                # 真实 RAG 冒烟运行
│   ├── judge_answers.py            # 答案盲评
│   └── import_workbook_qa.py       # Excel 问答导入
└── results/
    └── README.md                   # 结果命名与保密要求
```

## 快速校验

```powershell
.\.venv\Scripts\python.exe evaluation\scripts\validate_dataset.py `
  evaluation\datasets\template --check-files
```

## 数据集最小要求

每个数据集目录必须包含：

- `dataset.json`：数据集元信息。
- `corpus_manifest.jsonl`：知识源文件清单。
- `queries.jsonl`：问题、标注证据、标准答案和租户范围。
- `documents/`：原始知识文件；也可以通过 `corpus_root` 指向其他目录。

问题集的 qrels 必须标注到文档、页码、章节或字符区间。不能只记录
`expected_docs`，否则多文档问题的召回和排序结果会明显虚高。

## 评测结果

正式评测至少输出：

- 检索指标：Recall@5/10、nDCG@10、MRR@10、证据覆盖率。
- 回答指标：正确率、忠实度、引用支持率、正确拒答率。
- 安全指标：跨租户检索泄漏率，发布门槛固定为 `0`。
- 系统指标：p50/p95 延迟、单题成本、索引和入库耗时。

数据、基线和配置必须固定版本。测试集只用于验收，不用于调参。

正式执行前请先阅读
[EXECUTION_PLAN.md](EXECUTION_PLAN.md)，其中包含角色隔离、稳定证据标注、
OCR 前置评测、试点门槛、真实 RAG 运行、人工校准和统计验收规则。

当前 A/B 产出和 C 阶段交接说明见 [handoff/README.md](handoff/README.md)。
