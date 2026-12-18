"""P2 步骤 0.2：MRR@20 计算 bug 修正后的三轮回填校验（零 API，只读）。

`evaluate_b_retrieval.metrics()` 原实现对每个 k 都用 `ranked[:10]` 找首个命中，
导致 `mrr_at_20 == mrr_at_10`（v1/v2/v3 全部受影响）。修正为 `ranked[:k]` 后：
- v1/v2 归档文件（retrieval_metrics.json）未重跑，本脚本只读重算并记录在 mrr_recheck.json；
- v3 已由 `v3_evaluate_retrieval.py` 重算并写入 gold_v3_b_150/retrieval_metrics*.json。
"""
from __future__ import annotations

import json
from pathlib import Path

from evaluation.scripts.evaluate_b_retrieval import load_jsonl, metrics, required_chunks

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "evaluation/results/opt_p2_delivered/mrr_recheck.json"

ROUNDS = {
    "v1": (
        ROOT / "evaluation/datasets/marxism_v1/gold_300.jsonl",
        ROOT / "evaluation/results/gold_v1_b/rag_outputs.jsonl",
        ROOT / "evaluation/results/gold_v1_b/retrieval_metrics.json",
    ),
    "v2": (
        ROOT / "evaluation/datasets/marxism_v2/gold_v2.jsonl",
        ROOT / "evaluation/results/gold_v2_b/rag_outputs.jsonl",
        ROOT / "evaluation/results/gold_v2_b/retrieval_metrics.json",
    ),
    "v3": (
        ROOT / "evaluation/datasets/marxism_v3/gold_v3.jsonl",
        ROOT / "evaluation/results/gold_v3_b_150/rag_outputs.jsonl",
        ROOT / "evaluation/results/gold_v3_b_150/retrieval_metrics.json",
    ),
}


def main() -> None:
    report = {}
    for name, (gold_path, out_path, metrics_path) in ROUNDS.items():
        gold = {r["id"]: r for r in load_jsonl(gold_path)}
        outs = {r["id"]: r for r in load_jsonl(out_path)}
        rows = []
        for qid, row in gold.items():
            if row.get("task_type") == "no_answer":
                continue
            out = outs.get(qid)
            if out is None:
                continue
            rows.append({
                **row,
                "required_chunk_ids": required_chunks(row),
                "ranked_chunk_ids": [item["id"] for item in out["retrieved"]],
            })
        fixed = metrics(rows)
        recorded = json.load(open(metrics_path, encoding="utf-8"))["overall"]
        report[name] = {
            "query_count": fixed["query_count"],
            "recorded_mrr_at_10": recorded.get("mrr_at_10"),
            "recorded_mrr_at_20": recorded.get("mrr_at_20"),
            "fixed_mrr_at_10": fixed.get("mrr_at_10"),
            "fixed_mrr_at_20": fixed.get("mrr_at_20"),
            "fer_at_20": fixed.get("full_evidence_recall_at_20"),
            "note": "recorded 文件未改（v3 除外）" if name != "v3" else "v3 已重算写入",
        }
    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
