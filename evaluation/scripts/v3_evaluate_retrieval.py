"""v3 检索评测：对 60 题试点计算 @5/@10/@20 检索指标（程序客观计算，零 API）。

复用 v2 指标定义，但参数化数据集与结果目录，并把 gold 文件名改为 gold_v3.jsonl。
"""
from __future__ import annotations

import json
import math
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from evaluation.scripts.evaluate_b_retrieval import load_jsonl, metrics, required_chunks  # noqa: E402
from evaluation.scripts.retrieval_metrics_dual import dual_report  # noqa: E402

DATA = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"


def main():
    gold = {r["id"]: r for r in load_jsonl(DATA / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    joined, missing = [], []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if out is None:
            missing.append(qid)
            continue
        joined.append({**row, "required_chunk_ids": required_chunks(row),
                       "ranked_chunk_ids": [item["id"] for item in out["retrieved"]]})
    report = {
        "answerable_expected": sum(1 for g in gold.values() if g["task_type"] != "no_answer"),
        "answerable_evaluated": len(joined),
        "missing_answerable_ids": missing,
        "overall": metrics(joined),
        "by_split": {s: metrics([r for r in joined if r["split"] == s]) for s in ("dev", "test")},
        "by_task_type": {t: metrics([r for r in joined if r["task_type"] == t])
                         for t in ("single_doc_fact", "multihop")},
        "outputs_completed": len(outputs),
        "gold_count": len(gold),
        "note": "v3 150 题完整题库（75 道核心可答题参与检索计算；25 道口语变体不参与检索指标）；指标定义与 v1/v2 完全一致（MRR 已修正为按 top-k 取首命中，见 opt_p2_delivered/STEP0_REPORT.md）。",
    }
    (RUN / "retrieval_metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report["overall"].items()
                      if k in ("query_count", "full_evidence_recall_at_20", "hit_at_20", "ndcg_at_20", "mrr_at_20")},
                     ensure_ascii=False, indent=2))
    print("answerable", report["answerable_evaluated"], "/", report["answerable_expected"], "missing", missing)

    # 双口径：strict chunk_id + parent_unit 等价（父块单元快照存在时）
    snap_path = DATA / "parent_unit_snapshot.json"
    if snap_path.exists():
        parent_unit = json.load(open(snap_path, encoding="utf-8"))
        gold_map = {r["id"]: r for r in load_jsonl(DATA / "gold_v3.jsonl")}
        out_map = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
        dual = dual_report(gold_map, out_map, parent_unit,
                           note="v3 双口径；strict=chunk_id 严格匹配；parent_unit=required chunk 与检索块同属一个父块单元（context_expand_parent 实际送进 LLM 的语义单元）")
        (RUN / "retrieval_metrics_dual.json").write_text(
            json.dumps(dual, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        o = dual["overall"]
        print("DUAL overall: strict FER@20", o["full_evidence_recall_at_20"],
              "| parent FER@20", o["parent_full_evidence_recall_at_20"],
              "| parent soft@20", o["parent_required_evidence_recall_at_20"])
        print("wrote", RUN / "retrieval_metrics_dual.json")
    else:
        print("SKIP dual: parent_unit_snapshot.json 不存在，先运行 build_parent_snapshot.py")


if __name__ == "__main__":
    main()
