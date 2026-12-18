"""P0-2 离线检索优化实验：扫 K 与扩大候选池（零 API）。

复用 B 阶段冻结的 query_plan（query rewrite/PRF 的输出），只重跑检索融合部分，
因此完全不调用 deepseek。目的：看 FullEvidenceRecall 随 top_k / 候选池如何变化，
判断"加 K 能不能缓解找不全"。不改任何冻结产物，结果写入独立实验目录。

用法：
    python evaluation/scripts/opt_p0_k_sweep.py
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from app.query_planning import QueryPlan  # noqa: E402
from app.retrieval import hybrid_search  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, metrics, required_chunks  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_k_sweep"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def plan_from_dict(d: dict) -> QueryPlan:
    return QueryPlan(
        original_query=d["original_query"],
        standalone_query=d["standalone_query"],
        expansions=tuple(d.get("expansions", ())),
        warning=d.get("warning"),
        method=d.get("method", "frozen"),
    )


def retrieve_ranklist(settings, chunks, queries, top_k):
    """复现 prepare_answer_context 的多查询融合检索，返回融合后的候选 id 排名（不截断到 top_k）。"""
    embedding = embed_texts(list(queries), settings, purpose="query")
    candidate_k = min(max(top_k * 3, settings.retrieval_multi_query_candidates), 100)
    merged: dict[str, dict] = {}
    results_by_query = []
    for i, q in enumerate(queries):
        qemb = embedding.vectors[i] if i < len(embedding.vectors) else None
        res = hybrid_search(
            chunks, q,
            query_embedding=qemb,
            query_source=embedding.source,
            top_k=candidate_k,
            lexical_weight=settings.retrieval_lexical_weight,
            vector_weight=settings.retrieval_vector_weight,
            rrf_k=settings.retrieval_rrf_k,
        )
        results_by_query.append(res)
        w = (settings.query_original_weight if i == 0
             else settings.query_expansion_weight)
        for rank, item in enumerate(res, start=1):
            e = merged.setdefault(item["id"], dict(item))
            e["rrf_score"] = e.get("rrf_score", 0.0) + w / (60 + rank)
    ranked = sorted(merged.values(), key=lambda x: x["rrf_score"], reverse=True)
    coverage_ids = [r[0]["id"] for r in results_by_query[1:] if r]
    # 把每个扩展 query 的 top1 提到前面（coverage fusion 的近似），再接其余
    seen, ordered = set(), []
    for cid in coverage_ids:
        if cid not in seen:
            seen.add(cid)
        for item in ranked:
            if item["id"] == cid:
                ordered.append(item)
                break
    for item in ranked:
        if item["id"] not in seen:
            ordered.append(item)
    return [item["id"] for item in ordered]


def main():
    OUT.mkdir(parents=True, exist_ok=True)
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

    # 只对有冻结 query_plan 且非空白题做
    items = []
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out or not out.get("query_plan"):
            continue
        items.append({
            "id": qid,
            "row": row,
            "plan": plan_from_dict(out["query_plan"]),
            "frozen_top20": [x["id"] for x in out["retrieved"]],
        })
    print("evaluable with frozen plan", len(items), flush=True)

    configs = [
        ("baseline_k20_cand40", 20, 40),
        ("k30_cand60", 30, 60),
        ("k50_cand100", 50, 100),
        ("k100_cand100", 100, 100),
    ]
    result = {"meta": {
        "note": "复用冻结 query_plan 零 API 重跑；与 B 同检索权重/RRF/覆盖融合；对照基线 k20",
        "chunks": len(chunks), "evaluable": len(items),
        "settings": {"lexical": settings.retrieval_lexical_weight,
                     "vector": settings.retrieval_vector_weight,
                     "rrf_k": settings.retrieval_rrf_k},
    }, "configs": {}}

    for name, top_k, cand in configs:
        s = replace(settings, retrieval_multi_query_candidates=cand)
        t = time.time()
        rows = []
        for it in items:
            ranklist = retrieve_ranklist(s, chunks, it["plan"].queries, top_k)
            rows.append({
                **it["row"],
                "required_chunk_ids": required_chunks(it["row"]),
                "ranked_chunk_ids": ranklist,
            })
        m = metrics(rows)
        m["by_task_type"] = {
            ttype: metrics([r for r in rows if r["task_type"] == ttype])
            for ttype in ("single_doc_fact", "multihop")
        }
        m["elapsed_s"] = round(time.time() - t, 1)
        result["configs"][name] = m
        print(name, "FER@20", m.get("full_evidence_recall_at_20"),
              "FER@%d" % top_k, m.get(f"full_evidence_recall_at_{top_k}"),
              "hit@20", m.get("hit_at_20"),
              "multihop FER@20", m["by_task_type"]["multihop"].get("full_evidence_recall_at_20"),
              "elapsed", m["elapsed_s"], flush=True)

    with open(OUT / "k_sweep_results.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print("wrote", OUT / "k_sweep_results.json", flush=True)


if __name__ == "__main__":
    main()
