"""P2 步骤 2：PRF 扩展消融（零 API，固定锚点检索 A/B）。

背景：生产 `QUERY_PRF_ENABLED=true` 时，`app.answering.prepare_answer_context` 会把
`build_prf_query` 生成的 PRF 扩展 query 作为最后一条 query 参与 RRF（权重 0.75），
而 PDF 字间空格碎片会让这条 PRF query 混入噪声词。本脚本复用冻结 `query_plan`
（original / standalone / 2 条 LLM 扩展），只去掉最后一条 PRF query，用本地
bge-small-zh-v1.5 + BM25 + RRF 重放与 `prepare_answer_context` 完全一致的合并、
coverage fusion 流程（rerank backend=none），比较：
  - 臂 prod_prf：含冻结 PRF query（重放校验：top20 与冻结 retrieved 的一致性）
  - 臂 no_prf ：去掉 PRF query（其余 query/权重/coverage 全部不变）
指标（75 道核心可答题）：
  - strict FER@20、parent_unit FER@20（dual_report 口径）
  - delivered FER/soft @12000（生产预算）与 @32000（父块全送达）
只读冻结产物，不调用 deepseek；结果写 evaluation/results/opt_p2_prf_ablation/。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.answering import _apply_query_coverage, _merge_query_results  # noqa: E402
from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from app.query_planning import QueryPlan  # noqa: E402
from app.reranking import rerank_results  # noqa: E402
from app.retrieval import build_prf_query, hybrid_search  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.opt_p2_delivered_metrics import (  # noqa: E402
    agg,
    evidence_from_output,
    mirror_build_llm_context,
    question_metrics,
)
from evaluation.scripts.retrieval_metrics_dual import dual_report  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p2_prf_ablation"
WS = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
TOP_K = 20
PROD_BUDGET = 12000
FULL_BUDGET = 32000
ITEM_BUDGET = 3000


def replay_top_k(
    settings,
    chunks: list[dict],
    plan: dict,
    with_prf: bool,
    query_vectors: dict[str, list[float]],
    source: str,
) -> tuple[list[dict], dict]:
    """重放 prepare_answer_context 的排序/融合逻辑（rerank=none），返回 top_k evidence。"""
    original = plan.get("original_query") or plan.get("standalone_query") or ""
    standalone = plan.get("standalone_query") or original
    expansions = list(plan.get("expansions") or [])
    prf_query = expansions[-1] if expansions else None
    # 冻结 expansions 的最后一条是 PRF query；两臂都先只用 LLM 扩展，再按臂决定是否追加 PRF
    base_expansions = expansions[:-1] if prf_query else expansions
    base_plan = QueryPlan(
        original_query=original,
        standalone_query=standalone,
        expansions=tuple(base_expansions),
    )
    queries = list(base_plan.queries)
    candidate_k = min(
        max(TOP_K * 3, settings.retrieval_multi_query_candidates),
        100,
    )

    def search(q: str) -> list[dict]:
        return hybrid_search(
            chunks,
            q,
            query_embedding=query_vectors.get(q),
            query_source=source,
            top_k=candidate_k,
            lexical_weight=settings.retrieval_lexical_weight,
            vector_weight=settings.retrieval_vector_weight,
            rrf_k=settings.retrieval_rrf_k,
        )

    merged: dict[str, dict] = {}
    results_by_query: list[list[dict]] = []
    for query_index, query in enumerate(queries):
        query_results = search(query)
        results_by_query.append(query_results)
        if query_index == 0:
            query_weight = settings.query_original_weight
        elif query_index == 1 and standalone != original:
            query_weight = settings.query_rewrite_weight
        else:
            query_weight = settings.query_expansion_weight
        _merge_query_results(merged, query_results, query=query, weight=query_weight)

    initial_query_count = len(queries)
    prf_repro = None
    if with_prf and prf_query and prf_query not in queries:
        # 复算 PRF query 校验：冻结 expansions[-1] 应等于 build_prf_query(首查询 top seeds)
        if results_by_query and results_by_query[0]:
            recomputed = build_prf_query(
                chunks,
                results_by_query[0][: max(1, settings.query_prf_seed_count)],
                standalone,
                max_terms=max(1, settings.query_prf_max_terms),
            )
            prf_repro = recomputed == prf_query
        prf_results = search(prf_query)
        results_by_query.append(prf_results)
        _merge_query_results(merged, prf_results, query=prf_query, weight=settings.query_prf_weight)

    ranked_candidates = sorted(
        merged.values(),
        key=lambda item: (
            float(item.get("rrf_score", 0.0)),
            float(item.get("best_hybrid_score", 0.0)),
        ),
        reverse=True,
    )
    for item in ranked_candidates:
        item["score"] = round(float(item.pop("rrf_score", 0.0)), 8)
        item["hybrid_score"] = round(float(item.pop("best_hybrid_score", 0.0)), 8)
    rerank_limit = min(max(TOP_K, settings.retrieval_rerank_candidates), 100)
    coverage_ids = [
        results[0]["id"]
        for results in results_by_query[1:initial_query_count]
        if results
    ]
    rerank_pool = list(ranked_candidates[:rerank_limit])
    existing_ids = {item["id"] for item in rerank_pool}
    for coverage_id in coverage_ids:
        if coverage_id in existing_ids:
            continue
        coverage_item = next((item for item in ranked_candidates if item["id"] == coverage_id), None)
        if coverage_item is not None:
            rerank_pool.append(coverage_item)
            existing_ids.add(coverage_id)
    reranked_candidates, _ = rerank_results(
        settings=settings,
        question=standalone,
        items=rerank_pool,
        top_k=min(len(rerank_pool), rerank_limit + len(coverage_ids)),
    )
    if settings.query_coverage_fusion_enabled:
        evidence = _apply_query_coverage(reranked_candidates, coverage_ids, top_k=TOP_K)
    else:
        evidence = reranked_candidates[:TOP_K]
    meta = {
        "n_base_queries": initial_query_count,
        "n_coverage_ids": len(coverage_ids),
        "prf_reproduced": prf_repro,
    }
    return evidence, meta


def to_retrieved(evidence: list[dict]) -> list[dict]:
    return [
        {
            "id": item["id"],
            "document_id": item["document_id"],
            "document_name": item["document_name"],
            "page": item.get("page_number"),
            "location": item["location"],
            "score": item.get("score"),
            "text": item["text"],
        }
        for item in evidence
    ]


def parent_fer20(gold_row: dict, out: dict, parent_unit: dict) -> float:
    req = required_chunks(gold_row)
    units = {parent_unit.get(cid) for cid in req}
    units.discard(None)
    got_units = {parent_unit.get(x["id"]) for x in out["retrieved"]}
    got_units.discard(None)
    if not units:
        return 0.0
    return float(all(u in got_units for u in units))


def delivered_metrics(gold_row: dict, out: dict, parent_text: dict, parent_unit: dict) -> dict:
    evidence = evidence_from_output(out, parent_text)
    blocks, _ = mirror_build_llm_context(evidence, PROD_BUDGET, ITEM_BUDGET, True)
    m_prod = question_metrics(gold_row, out, blocks, parent_unit)
    blocks_full, _ = mirror_build_llm_context(evidence, FULL_BUDGET, ITEM_BUDGET, True)
    m_full = question_metrics(gold_row, out, blocks_full, parent_unit)
    return {"prod": m_prod, "full": m_full}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WS)
    assert settings.retrieval_rerank_backend in {"", "none", "off"}, settings.retrieval_rerank_backend
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, warnings = build_chunks(
        dataset_dir=DS, manifest=manifest, documents=documents, settings=settings
    )
    print("chunks", len(chunks), "warnings", len(warnings), flush=True)

    parent_text = json.load(open(DS / "parent_text_snapshot.json", encoding="utf-8"))
    parent_unit = json.load(open(DS / "parent_unit_snapshot.json", encoding="utf-8"))
    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs_frozen = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}
    answerable = [qid for qid, g in gold.items() if g.get("task_type") != "no_answer"]
    assert len(answerable) == 75, len(answerable)

    # 批量预计算全部唯一 query 的 embedding（冻结 plan 的 queries 覆盖两臂所需）
    unique_queries: list[str] = []
    seen: set[str] = set()
    for qid in answerable:
        plan = outputs_frozen[qid].get("query_plan") or {}
        for q in plan.get("queries") or []:
            if q and q not in seen:
                seen.add(q)
                unique_queries.append(q)
    emb = embed_texts(unique_queries, settings, purpose="query")
    source = emb.source
    query_vectors = {
        q: emb.vectors[i] for i, q in enumerate(unique_queries) if i < len(emb.vectors)
    }
    print("queries", len(unique_queries), "embed_source", source, flush=True)

    outputs_by_arm: dict[str, dict[str, dict]] = {"prod_prf": {}, "no_prf": {}}
    replay_meta: dict[str, dict] = {}
    prf_repro_stats = {"checked": 0, "matched": 0, "mismatched_ids": []}
    fidelity = {
        "prod_prf_exact_set": 0,
        "prod_prf_top10_prefix": 0,
        "prod_prf_overlap_sum": 0,
        "no_prf_changed_vs_prod_prf": 0,
        "no_prf_changed_vs_frozen": 0,
    }

    for i, qid in enumerate(answerable, start=1):
        plan = outputs_frozen[qid].get("query_plan") or {}
        arm_meta = {}
        for arm, with_prf in (("prod_prf", True), ("no_prf", False)):
            evidence, meta = replay_top_k(settings, chunks, plan, with_prf, query_vectors, source)
            arm_meta[arm] = meta
            outputs_by_arm[arm][qid] = {"id": qid, "retrieved": to_retrieved(evidence)}
            if arm == "prod_prf" and meta.get("prf_reproduced") is not None:
                prf_repro_stats["checked"] += 1
                if meta["prf_reproduced"]:
                    prf_repro_stats["matched"] += 1
                else:
                    prf_repro_stats["mismatched_ids"].append(qid)
        replay_meta[qid] = arm_meta
        frozen_ids = [x["id"] for x in outputs_frozen[qid]["retrieved"]]
        prf_ids = [x["id"] for x in outputs_by_arm["prod_prf"][qid]["retrieved"]]
        noprf_ids = [x["id"] for x in outputs_by_arm["no_prf"][qid]["retrieved"]]
        if set(prf_ids) == set(frozen_ids):
            fidelity["prod_prf_exact_set"] += 1
        if prf_ids[:10] == frozen_ids[:10]:
            fidelity["prod_prf_top10_prefix"] += 1
        fidelity["prod_prf_overlap_sum"] += len(set(prf_ids) & set(frozen_ids))
        if noprf_ids != prf_ids:
            fidelity["no_prf_changed_vs_prod_prf"] += 1
        if noprf_ids != frozen_ids:
            fidelity["no_prf_changed_vs_frozen"] += 1
        if i % 15 == 0 or i == len(answerable):
            print("replayed", i, "/", len(answerable), "prf_repro",
                  prf_repro_stats["matched"], "/", prf_repro_stats["checked"], flush=True)

    results: dict = {
        "meta": {
            "note": "P2 步骤2 PRF 扩展消融（零 API）：冻结 query_plan 去掉最后一条 PRF query 重放检索",
            "chunks": len(chunks),
            "answerable_core": len(answerable),
            "embedding_source": source,
            "top_k": TOP_K,
            "settings": {
                k: getattr(settings, k)
                for k in (
                    "query_original_weight", "query_rewrite_weight", "query_expansion_weight",
                    "query_prf_weight", "query_prf_seed_count", "query_prf_max_terms",
                    "query_coverage_fusion_enabled", "retrieval_multi_query_candidates",
                    "retrieval_rerank_backend", "retrieval_lexical_weight",
                    "retrieval_vector_weight", "retrieval_rrf_k",
                )
            },
            "prf_repro_check": prf_repro_stats,
            "replay_fidelity": {
                **{k: v for k, v in fidelity.items() if k != "prod_prf_overlap_sum"},
                "prod_prf_mean_overlap": round(fidelity["prod_prf_overlap_sum"] / len(answerable), 3),
            },
        },
        "arms": {},
    }

    arm_metrics: dict[str, dict] = {}
    for arm in ("prod_prf", "no_prf"):
        dual = dual_report(gold, outputs_by_arm[arm], parent_unit, note=f"P2 步骤2 PRF 消融：臂 {arm}")
        per_q = {
            qid: delivered_metrics(gold[qid], outputs_by_arm[arm][qid], parent_text, parent_unit)
            for qid in answerable
        }
        arm_metrics[arm] = per_q
        deliver_summary = {}
        for budget_key in ("prod", "full"):
            vals = [per_q[q][budget_key] for q in answerable]
            deliver_summary[budget_key] = {
                **agg(vals),
                "budget_dropped_units": sum(m["n_budget_dropped_units"] for m in vals),
                "not_retrieved_units": sum(m["n_not_retrieved_units"] for m in vals),
                "delivered_units": sum(m["n_required_units_delivered"] for m in vals),
                "required_units": sum(m["n_required_units"] for m in vals),
            }
        by_task = {}
        for task in ("single_doc_fact", "multihop"):
            ids_t = [q for q in answerable if gold[q]["task_type"] == task]
            by_task[task] = {
                "parent_fer20": round(
                    sum(parent_fer20(gold[q], outputs_by_arm[arm][q], parent_unit) for q in ids_t)
                    / len(ids_t), 4),
                "delivered_fer_prod": agg([per_q[q]["prod"] for q in ids_t])["fer"],
                "delivered_soft_prod": agg([per_q[q]["prod"] for q in ids_t])["soft"],
                "delivered_fer_full": agg([per_q[q]["full"] for q in ids_t])["fer"],
                "delivered_soft_full": agg([per_q[q]["full"] for q in ids_t])["soft"],
            }
        results["arms"][arm] = {
            "dual_overall": dual["overall"],
            "dual_by_task_type": dual["by_task_type"],
            "delivered": deliver_summary,
            "delivered_by_task_type": by_task,
        }
        print(arm, "strict_fer20", dual["overall"]["full_evidence_recall_at_20"],
              "parent_fer20", dual["overall"]["parent_full_evidence_recall_at_20"],
              "delivered_prod", deliver_summary["prod"],
              "delivered_full", deliver_summary["full"], flush=True)

    # 逐题配对变化
    paired = {}
    keys = {
        "parent_fer20": lambda arm, q: parent_fer20(gold[q], outputs_by_arm[arm][q], parent_unit),
        "delivered_fer_prod": lambda arm, q: float(arm_metrics[arm][q]["prod"]["fer"] == 1.0),
        "delivered_fer_full": lambda arm, q: float(arm_metrics[arm][q]["full"]["fer"] == 1.0),
    }
    for name, fn in keys.items():
        a_vals = {q: fn("prod_prf", q) for q in answerable}
        b_vals = {q: fn("no_prf", q) for q in answerable}
        paired[name] = {
            "prod_prf_mean": round(sum(a_vals.values()) / len(a_vals), 4),
            "no_prf_mean": round(sum(b_vals.values()) / len(b_vals), 4),
            "no_prf_gained": sorted(q for q in answerable if b_vals[q] > a_vals[q]),
            "no_prf_lost": sorted(q for q in answerable if b_vals[q] < a_vals[q]),
        }
    results["paired"] = paired
    results["replay_meta"] = replay_meta

    per_q_detail = {
        arm: {q: arm_metrics[arm][q] for q in answerable} for arm in ("prod_prf", "no_prf")
    }
    (OUT / "prf_ablation.json").write_text(
        json.dumps({**results, "per_question": per_q_detail}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    for arm in ("prod_prf", "no_prf"):
        with open(OUT / f"top20_{arm}.jsonl", "w", encoding="utf-8") as f:
            for qid in answerable:
                f.write(json.dumps(outputs_by_arm[arm][qid], ensure_ascii=False) + "\n")
    print("wrote", OUT / "prf_ablation.json", flush=True)


if __name__ == "__main__":
    main()
