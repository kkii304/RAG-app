# 结果目录

建议每次运行生成一个独立目录：

```text
results/
└── 2026-12-13_business_smoke_v1_production_<commit>/
    ├── config.json
    ├── summary.json
    ├── per_query.jsonl
    ├── errors.jsonl
    └── report.md
```

记录必须包含：

- Git commit。
- 数据集名称和版本。
- Embedding、reranker、LLM 的模型名。
- 运行时间、机器或容器环境。
- 完整指标和逐题原始结果。

真实用户问题、私有文档片段和 API Key 不得提交到公开仓库。受限数据报告
应存放在受控存储中，仓库内只保留脱敏汇总。
