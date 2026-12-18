"""全量 75 题实测：旧生产配置 vs 新生产配置的 parent FER@20（零 API，纯检索）。

旧配置 = retrieve_ranklist(top_k=20)[:20]（backend=none, candidates=20 的检索结果）
新配置 = retrieve_ranklist(top_k=100) 前40 经 cross-encoder 重排取 top20（backend=cross_encoder, candidates=100）

这是首次在**全量**上实测新配置的召回，替代此前的 headroom 折算。
不改冻结产物，结果写 results/opt_p1_rerank/full_compare.json。

用法（须用 .venv，CPU 约 25 分钟）：
    .venv/Scripts/python.exe -u evaluation/scripts/opt_p1_rerank_full_compare.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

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
SCORE_N = 40

PUNIT = {}


def groups(rows):
    return {
        "overall": agg(rows, PUNIT),
        "single_doc": agg([r for r in rows if r["task_type"] == "single_doc_fact"], PUNIT),
        "multihop": agg([r for r in rows if r["task_type"] == "multihop"], PUNIT),
    }


def delta(a, b, keys=("parent_fer@20", "strict_fer@20", "ndcg@20")):
    return {k: round(b[k] - a[k], 4) for k in keys}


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
        pool100 = retrieve_ranklist(settings, chunks, plan.queries, 100)[:100]
        items.append({
            "id": qid, "task_type": row["task_type"],
            "standalone": plan.standalone_query or plan.original_query,
            "pool20": pool20, "pool100": pool100, "req": required_chunks(row),
        })
    print("evaluable", len(items), flush=True)

    def passage(cid):
        c = chunk_by_id.get(cid, {})
        return "\n".join(p for p in (
            str(c.get("document_name") or "").strip(),
            str(c.get("heading_path") or "").strip(),
            str(c.get("text") or "").strip(),
        ) if p)

    from sentence_transformers import CrossEncoder
    model = CrossEncoder(str(MODEL_DIR), local_files_only=True, device="cpu")

    pairs, owner = [], []
    for qi, it in enumerate(items):
        for cid in it["pool100"][:SCORE_N]:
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
    details = []
    for qi, it in enumerate(items):
        old = it["pool20"]                                      # 旧配置：无 rerank, pool20
        scored = sorted(by_q[qi], key=lambda x: x[1], reverse=True)
        new = [cid for cid, _ in scored][:20]                   # 新配置：pool100+rerank
        old_rows.append({"ranked": old, "req": it["req"], "task_type": it["task_type"]})
        new_rows.append({"ranked": new, "req": it["req"], "task_type": it["task_type"]})

        def fer(rk):
            units = {PUNIT.get(c) for c in rk[:20]}
            units.discard(None)
            return float(bool(it["req"]) and all(PUNIT.get(c) in units for c in it["req"]))
        details.append({"id": it["id"], "task_type": it["task_type"],
                        "old_fer": fer(old), "new_fer": fer(new)})

    old = groups(old_rows)
    new = groups(new_rows)
    effects = {grp: delta(old[grp], new[grp]) for grp in ("overall", "single_doc", "multihop")}

    saved = sum(1 for d in details if d["new_fer"] > d["old_fer"])
    lost = sum(1 for d in details if d["new_fer"] < d["old_fer"])
    result = {
        "meta": {
            "note": "全量 75 题实测：旧生产(pool20 无rerank) vs 新生产(pool100+cross-encoder)，零 API",
            "n": len(items), "score_n": SCORE_N, "pairs": len(pairs), "score_s": score_s,
            "ms_per_pair": round(score_s * 1000 / max(len(pairs), 1), 2),
            "old": "retrieve_ranklist(top_k=20)[:20] —— backend=none, candidates=20",
            "new": "retrieve_ranklist(top_k=100) 前40 经 cross-encoder 重排取 top20 —— 生产新默认",
        },
        "old_production": old, "new_production": new, "delta": effects,
        "saved_questions": saved, "lost_questions": lost, "details": details,
    }
    (OUT / "full_compare.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# 全量 75 题：rerank 默认化前后召回对比（实测，零 API）\n",
          f"首次在全量上实测新生产配置。打分 {len(pairs)} 对，{score_s}s（CPU），"
          f"saved={saved} 题 / lost={lost} 题。\n",
          "| 分组 | 旧生产 parent FER@20 | 新生产 parent FER@20 | 变化 | 旧 nDCG → 新 nDCG |",
          "|---|---:|---:|---:|---:|"]
    for grp, gname in (("overall", "overall"), ("single_doc", "单文档"), ("multihop", "多跳")):
        o, n, d = old[grp], new[grp], effects[grp]
        md.append(f"| {gname} | {o['parent_fer@20']:.4f} | {n['parent_fer@20']:.4f} | "
                  f"{d['parent_fer@20']:+.4f} | {o['ndcg@20']:.4f} → {n['ndcg@20']:.4f} |")
    md.append(f"\n- 救回 {saved} 题、回退 {lost} 题（parent FER@20 口径）。\n")
    (OUT / "FULL_COMPARE_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("OLD", old, flush=True)
    print("NEW", new, flush=True)
    print("DELTA", effects, "saved", saved, "lost", lost, flush=True)
    print("wrote full_compare.json", flush=True)


if __name__ == "__main__":
    main()
