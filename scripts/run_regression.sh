#!/usr/bin/env bash
# V1.2 回归门禁：每次 prompt / 检索策略变更前必须全绿。
# 用法：bash scripts/run_regression.sh
set -euo pipefail

cd "$(dirname "$0")/.."
PY=".venv/bin/python"
if [ ! -x "$PY" ]; then
  PY="python"
fi

echo "==> [1/2] 运行 pytest 全量回归（含 V1.2 数据飞轮测试）"
"$PY" -m pytest -q

echo "==> [2/2] 导出线上 badcase（供 A/C 角色回流评测）"
"$PY" scripts/export_badcases.py || true

echo "==> 回归完成"
