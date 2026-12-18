"""折中方案实测：candidates=50 的全量召回增益 + 延迟（零 API）。

正确模拟生产 candidates=50：
- 检索 retrieve_ranklist(top_k=50) 得融合 pool，取前 50（= rerank_limit）
- cross-encoder 对这 50 个全部打分，截 top20 送入答案
- 对比旧生产 pool20 无 rerank 的 parent FER@20
- 延迟：prepare_answer_context 在 candidates=50 下预热后测 N 题（含 rerank，不含 LLM 生成）

结果写 results/opt_p1_rerank/pool50_eval.json。不改冻结产物。
用法：.venv/Scripts/python.exe -u evaluation/scripts/opt_p1_rerank_pool50_eval.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.answering import prepare_answer_context  # noqa: E402
from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402
from evaluation.scripts.opt_p1_rerank_ab import agg  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_rerank"
MODEL_DIR = ROOT / ".model_cache/bge-reranker-base"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
POOL = 50

PUNIT = {}


def groups(rows):
    return {
        "overall": agg(rows, PUNIT),
        "single_doc": agg([r for r in rows if r["task_type"] == "single_doc_fact"], PUNIT),
        "multihop": agg([r for r in rows if r["task_type"] == "multihop"], PUNIT),
    }


def delta(a, b, keys=("parent_fer@20", "strict_fer@20", "ndcg@20")):
    return {k: round(b[k] - a[k], 4) for k in keys}


def pct(xs, q):
    s = sorted(xs)
    k = min(len(s) - 1, int(round((len(s) - 1) * q)))
    return round(s[k], 3)


def main():
    global PUNIT
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    chunk_by_id = {c["id"]: c for c in chunks}
    snap = json.loads((DS / "parent_unit_snapshot.json").read_text(encoding="utf-8"))
    PUNIT = snap.get("mapping", snap)
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        plan = plan_from_dict(out["query_plan"])
        pool20 = retrieve_ranklist(settings, chunks, plan.queries, 20)[:20]
        pool50 = retrieve_ranklist(settings, chunks, plan.queries, POOL)[:POOL]
        items.append({"id": qid, "task_type": row["task_type"],
                      "standalone": plan.standalone_query or plan.original_query,
                      "pool20": pool20, "pool50": pool50, "req": required_chunks(row)})
    print("evaluable", len(items), "pool", POOL, flush=True)

    def passage(cid):
        c = chunk_by_id.get(cid, {})
        return "\n".join(p for p in (str(c.get("document_name") or "").strip(),
                                     str(c.get("heading_path") or "").strip(),
                                     str(c.get("text") or "").strip()) if p)

    from sentence_transformers import CrossEncoder
    model = CrossEncoder(str(MODEL_DIR), local_files_only=True, device="cpu")
    pairs, owner = [], []
    for qi, it in enumerate(items):
        for cid in it["pool50"]:
            pairs.append((it["standalone"], passage(cid)))
            owner.append((qi, cid))
    print("pairs", len(pairs), flush=True)
    t = time.time()
    scores = model.predict(pairs, batch_size=64, show_progress_bar=False)
    score_s = round(time.time() - t, 2)
    print("scored in", score_s, "s", flush=True)

    by_q = {}
    for (qi, cid), sc in zip(owner, scores):
        by_q.setdefault(qi, []).append((cid, float(sc)))

    old_rows, new_rows = [], []
    for qi, it in enumerate(items):
        scored = sorted(by_q[qi], key=lambda x: x[1], reverse=True)
        new20 = [cid for cid, _ in scored][:20]
        old_rows.append({"ranked": it["pool20"], "req": it["req"], "task_type": it["task_type"]})
        new_rows.append({"ranked": new20, "req": it["req"], "task_type": it["task_type"]})
    old, new = groups(old_rows), groups(new_rows)
    effects = {g: delta(old[g], new[g]) for g in ("overall", "single_doc", "multihop")}

    # 延迟：candidates=50 的 prepare_answer_context（预热后）
    cfg50 = replace(settings, retrieval_rerank_backend="cross_encoder",
                    retrieval_rerank_candidates=50)
    questions = [r["question"] for r in gold.values() if r["task_type"] != "no_answer"][:8]
    prepare_answer_context(settings=cfg50, chunks=chunks, question=questions[0], top_k=20)  # 预热
    lat = []
    for q in questions:
        t = time.perf_counter()
        prepare_answer_context(settings=cfg50, chunks=chunks, question=q, top_k=20)
        lat.append(round(time.perf_counter() - t, 3))
    latency = {"n": len(lat), "mean_s": round(sum(lat) / len(lat), 3),
               "p50_s": pct(lat, 0.5), "p95_s": pct(lat, 0.95), "per_query_s": lat}

    result = {
        "meta": {"note": "折中方案 candidates=50 全量实测（零 API）", "n": len(items),
                 "pool": POOL, "pairs": len(pairs), "score_s": score_s,
                 "ms_per_pair": round(score_s * 1000 / max(len(pairs), 1), 2),
                 "baseline": "pool20 无 rerank（旧生产）", "new": "pool50+cross-encoder 截 top20"},
        "old_production": old, "pool50_new": new, "delta": effects,
        "latency_pool50": latency,
        "latency_ref": {"old_mean_s": 0.894, "old_p95_s": 1.209,
                        "pool100_mean_s": 24.811, "pool100_p95_s": 28.169},
    }
    (OUT / "pool50_eval.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 折中方案 candidates=50 实测（零 API）\n",
          f"全量 {len(items)} 题，打分 {len(pairs)} 对 {score_s}s。\n",
          "| 分组 | 旧生产 parent FER@20 | pool50+rerank | 变化 | 旧 nDCG → 新 nDCG |",
          "|---|---:|---:|---:|---:|"]
    for g, gn in (("overall", "overall"), ("single_doc", "单文档"), ("multihop", "多跳")):
        o, n, d = old[g], new[g], effects[g]
        md.append(f"| {gn} | {o['parent_fer@20']:.4f} | {n['parent_fer@20']:.4f} | "
                  f"{d['parent_fer@20']:+.4f} | {o['ndcg@20']:.4f} → {n['ndcg@20']:.4f} |")
    md.append(f"\n**延迟**（预热后，检索+rerank，不含 LLM）：pool50 均值 {latency['mean_s']}s / "
              f"p95 {latency['p95_s']}s；对照旧生产 0.89s/1.21s、pool100 24.8s/28.2s。\n")
    (OUT / "POOL50_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("OLD", old["overall"], flush=True)
    print("NEW50", new["overall"], flush=True)
    print("DELTA", effects["overall"], flush=True)
    print("LATENCY pool50", latency, flush=True)
    print("wrote pool50_eval.json", flush=True)


if __name__ == "__main__":
    main()
