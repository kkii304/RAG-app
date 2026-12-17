"""P1 rerank 候选池扫描（批量预测加速版）：rerank 能否从大池挑证据进 top20（零 API）。

背景：opt_p1_rerank_ab.py 用 pool=20（=最终 top20），rerank 只重排不换集合，
召回指标必然不变（集合相同）。rerank 真正价值在于：候选池 > top20 时，
cross-encoder 把池外的必需证据挑进 top20。生产 retrieval_rerank_candidates=20
使 rerank 无用武之地——本实验验证"放大候选池 + rerank"是否值得改生产配置。

加速：一次性对所有题的所有 (query, passage) 对批量打分（单次 predict），
再从同一次打分派生 pool=20/50/100 三档，避免逐题×逐档重复 forward。

设计（固定冻结 query_plan 检索，零 API）：
- 对每题用冻结 queries 检索出 top100 候选池（rerank 关闭）。
- 一次批量 cross-encoder 按 standalone_query 给所有 (query, passage) 打分。
- 各档 pool=p：baseline=候选池原序前20；rerank=池内按分数重排取前20。
- 双口径评估 strict/parent FER@20 + nDCG@20，overall/单文档/多跳分组。
- 记录打分耗时。
- 不改冻结产物；结果写 results/opt_p1_rerank/pool_sweep.json。

用法（须用 .venv）：
    .venv/Scripts/python.exe evaluation/scripts/opt_p1_rerank_pool_sweep.py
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
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402
from evaluation.scripts.opt_p1_rerank_ab import agg  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p1_rerank"
MODEL_DIR = ROOT / ".model_cache/bge-reranker-base"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
MAXPOOL = 100
TIERS = (20, 50, 100)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest,
                             documents=documents, settings=settings)
    chunk_by_id = {c["id"]: c for c in chunks}
    snap = json.loads((DS / "parent_unit_snapshot.json").read_text(encoding="utf-8"))
    parent_unit_by_id = snap.get("mapping", snap)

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
        pool = retrieve_ranklist(settings, chunks, plan.queries, MAXPOOL)[:MAXPOOL]
        items.append({
            "id": qid, "task_type": row["task_type"],
            "standalone": plan.standalone_query or plan.original_query,
            "pool": pool, "req": required_chunks(row),
        })
    pool_lens = [len(it["pool"]) for it in items]
    print("evaluable", len(items), "pool len min/med/max",
          min(pool_lens), sorted(pool_lens)[len(pool_lens)//2], max(pool_lens), flush=True)

    def passage(cid):
        c = chunk_by_id.get(cid, {})
        return "\n".join(p for p in (
            str(c.get("document_name") or "").strip(),
            str(c.get("heading_path") or "").strip(),
            str(c.get("text") or "").strip(),
        ) if p)

    from sentence_transformers import CrossEncoder
    model = CrossEncoder(str(MODEL_DIR), local_files_only=True, device="cpu")

    # 一次批量打分：展开所有 (query, passage)
    pairs, owner = [], []
    for qi, it in enumerate(items):
        for cid in it["pool"]:
            pairs.append((it["standalone"], passage(cid)))
            owner.append((qi, cid))
    print("total pairs to score", len(pairs), flush=True)
    t0 = time.time()
    scores = model.predict(pairs, batch_size=64, show_progress_bar=False)
    score_s = round(time.time() - t0, 2)
    print("batch scored in", score_s, "s", flush=True)

    # 按题聚合分数
    by_q: dict[int, list[tuple[str, float]]] = {}
    for (qi, cid), sc in zip(owner, scores):
        by_q.setdefault(qi, []).append((cid, float(sc)))

    result = {
        "meta": {
            "note": "rerank 候选池扫描：放大候选池后 cross-encoder 能否把池外证据挑进 top20",
            "model": str(MODEL_DIR), "evaluable": len(items),
            "pool_len_min_med_max": [min(pool_lens), sorted(pool_lens)[len(pool_lens)//2], max(pool_lens)],
            "total_pairs_scored": len(pairs), "batch_score_s": score_s,
            "tiers": list(TIERS),
        },
        "tiers": {},
    }

    for p in TIERS:
        base_rows, rr_rows = [], []
        for qi, it in enumerate(items):
            cand = it["pool"][:p]
            base_rows.append({"ranked": cand, "req": it["req"], "task_type": it["task_type"]})
            scored = sorted(by_q[qi][:p], key=lambda x: x[1], reverse=True)
            rr_rows.append({"ranked": [cid for cid, _ in scored][:20],
                            "req": it["req"], "task_type": it["task_type"]})
        rep = lambda rows: {
            "overall": agg(rows, parent_unit_by_id),
            "single_doc": agg([r for r in rows if r["task_type"] == "single_doc_fact"], parent_unit_by_id),
            "multihop": agg([r for r in rows if r["task_type"] == "multihop"], parent_unit_by_id),
        }
        b, r = rep(base_rows), rep(rr_rows)
        result["tiers"][str(p)] = {"baseline": b, "rerank": r}
        print(f"pool={p}: parentFER {b['overall']['parent_fer@20']}->{r['overall']['parent_fer@20']} "
              f"nDCG {b['overall']['ndcg@20']}->{r['overall']['ndcg@20']} "
              f"multi parentFER {b['multihop']['parent_fer@20']}->{r['multihop']['parent_fer@20']}", flush=True)

    (OUT / "pool_sweep.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

    md = ["# P1 rerank 候选池扫描结果\n",
          f"批量打分 {len(pairs)} 对，耗时 {score_s}s。固定冻结 query_plan 检索，"
          "cross-encoder 从更大候选池挑证据进 top20（零 API）。\n",
          "## 各档 top20 指标（overall）\n",
          "| pool | baseline parent FER | rerank parent FER | baseline nDCG | rerank nDCG |",
          "|---:|---:|---:|---:|---:|"]
    for p in TIERS:
        d = result["tiers"][str(p)]
        b, r = d["baseline"]["overall"], d["rerank"]["overall"]
        md.append(f"| {p} | {b['parent_fer@20']} | {r['parent_fer@20']} | {b['ndcg@20']} | {r['ndcg@20']} |")
    md.append("")
    md.append("## 决策解读\n")
    b20 = result["tiers"]["20"]["baseline"]["overall"]
    r100 = result["tiers"]["100"]["rerank"]["overall"]
    md.append(f"- 生产配置(pool=20)：rerank 只重排不换集合，parent FER@20 恒为 {b20['parent_fer@20']}。\n")
    md.append(f"- 放大池到 100 + rerank：parent FER@20 = {r100['parent_fer@20']}，"
              f"相对 baseline {b20['parent_fer@20']} "
              f"{'有提升' if r100['parent_fer@20'] > b20['parent_fer@20'] else '无提升'}。\n")
    (OUT / "POOL_SWEEP_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("wrote pool_sweep.json and POOL_SWEEP_REPORT.md", flush=True)


if __name__ == "__main__":
    main()
