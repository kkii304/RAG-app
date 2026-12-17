"""P0 深度诊断：必需证据到底卡在哪一步（零 API）。

对每题，取候选池 top100 的融合排名，统计每个 required chunk 的位置：
- 未进池（candidate_k=100 都没有）→ 召回层的锅（BM25/dense 没捞到）
- 在 21-100 名 → 排序层的锅（召回了但排太后，rerank/覆盖能救）
- 在 top20 → 已召回，plenitude 问题在生成层

输出位置分布，决定 P0/P1 优先级。不改冻结产物。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_k_sweep"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def main():
    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE
    )
    t0 = time.time()
    manifest = json.load(open(DS / "dataset.json", encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(
        dataset_dir=DS, manifest=manifest, documents=documents, settings=settings
    )
    print("chunks", len(chunks), "load_s", round(time.time() - t0, 1), flush=True)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    buckets = {"in_top20": 0, "rank_21_50": 0, "rank_51_100": 0, "not_in_pool": 0}
    total_req = 0
    missing_examples = []
    deep_examples = []
    per_q = []

    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        plan = plan_from_dict(out["query_plan"])
        ranklist = retrieve_ranklist(settings, chunks, plan.queries, 20)
        req = required_chunks(row)
        total_req += len(req)
        qstat = {"in_top20": 0, "rank_21_50": 0, "rank_51_100": 0, "not_in_pool": 0, "req": len(req)}
        for cid in req:
            if cid in ranklist[:20]:
                pos = "in_top20"
            elif cid in ranklist[20:50]:
                pos = "rank_21_50"
            elif cid in ranklist[50:100]:
                pos = "rank_51_100"
            else:
                pos = "not_in_pool"
            buckets[pos] += 1
            qstat[pos] += 1
            if pos == "not_in_pool" and len(missing_examples) < 8:
                missing_examples.append({"qid": qid, "task_type": row["task_type"],
                                         "chunk": cid, "question": row["question"][:60]})
            if pos in ("rank_21_50", "rank_51_100") and len(deep_examples) < 8:
                deep_examples.append({"qid": qid, "task_type": row["task_type"],
                                      "chunk": cid, "pos": ranklist.index(cid) + 1,
                                      "question": row["question"][:60]})
        per_q.append({"qid": qid, "task_type": row["task_type"], **qstat})

    report = {
        "meta": {"note": "candidate_pool=100（cand=40 上限），按 required chunk 位置分桶；零 API 复用冻结 query_plan",
                 "total_required_chunks": total_req, "questions": len(per_q)},
        "buckets": buckets,
        "bucket_rates": {k: round(v / total_req, 4) for k, v in buckets.items()},
        "not_in_pool_examples": missing_examples,
        "deep_rank_examples": deep_examples,
        "by_task_type": {
            t: {
                "questions": sum(1 for q in per_q if q["task_type"] == t),
                "req": sum(q["req"] for q in per_q if q["task_type"] == t),
                "buckets": {k: sum(q[k] for q in per_q if q["task_type"] == t)
                            for k in ("in_top20", "rank_21_50", "rank_51_100", "not_in_pool")},
            }
            for t in ("single_doc_fact", "multihop")
        },
    }
    with open(OUT / "diagnose_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("buckets", buckets, "rates", report["bucket_rates"], flush=True)
    print("by_task_type", json.dumps(report["by_task_type"], ensure_ascii=False), flush=True)
    print("wrote", OUT / "diagnose_results.json", flush=True)


if __name__ == "__main__":
    main()
