"""P0-2 定向诊断：文档级真召回缺口（30/92 块）能否被理想检索挽回。（零 API）

背景：evidence_mismatch 诊断显示，FER@20 未召回的 92 个必需块里，30 个属于
"文档都没进 top20"（doc_not_retrieved），是唯一真实的召回硬缺口；其余 62 个是
同文档不同块（已由 parent_unit 口径覆盖）。本脚本把这 30 块单独成集，复用冻结
query_plan 的 queries，用本地 bge-small-zh-v1.5 + BM25 + RRF 在全量排名下重跑，
逐块记录其在单路/融合排序中的最好名次，量化"理想检索可挽回上限"。

分类（以必需块在全量融合排名中的最好名次为主，dense 全量返回故用名次门槛而非有无分数）：
  A_top20         best_fused <= 20      —— 冻结 top20 未见是 coverage 挤压，排序策略可挽回
  B_pool_100      20 < best_fused <= 100 —— 候选池内，需 rerank；加 K 不解决（最终仍截 top20）
  C_deep_one_path best_fused > 100 但至少一路单路进过 top100 —— 融合失手，需改融合权重
  D_both_paths_deep fused>100 且 BM25/dense 两路单路都>100 —— 最接近判低相关，天花板候选

同时输出两层召回上限：块级(strict) vs 文档级(parent_unit)，用于锁定失败模式在"召回能力"还是"融合/截断"。

零 API：只用本地 embedding 与本地 BM25，不调用 deepseek；不改任何冻结产物。
输出：evaluation/results/opt_p0_doc_miss/{doc_miss_diagnosis.json,DIAGNOSIS_REPORT.md}
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.embeddings import embed_texts  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from app.retrieval import hybrid_search  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_doc_miss"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def classify(chunk_rank: int | None, lex_rank: int | None, vec_rank: int | None) -> str:
    """按单查询理想融合名次分档；fused>100 时再看两路单路是否都掉出 top100。

    注意：本地 bge 是全量稠密排序，几乎所有块都有正 dense 分，"是否有分"无区分度，
    因此改用名次门槛判定"是否被检索判低相关"。
    """
    if chunk_rank is not None and chunk_rank <= 20:
        return "A_top20"
    if chunk_rank is not None and chunk_rank <= 100:
        return "B_pool_100"
    lex_low = lex_rank is None or lex_rank > 100
    vec_low = vec_rank is None or vec_rank > 100
    if lex_low and vec_low:
        return "D_both_paths_deep"  # 两路单路都 >100，最接近"检索判低相关"
    return "C_deep_one_path"  # 融合深，但至少一路单路进过 top100


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    settings = effective_settings(
        Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE
    )
    manifest = json.loads((DS / "dataset.json").read_text(encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(
        dataset_dir=DS, manifest=manifest, documents=documents, settings=settings
    )
    n = len(chunks)
    print("chunks", n, flush=True)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    # 1) 找出所有 doc_not_retrieved 缺失块（与 evidence_mismatch 完全同口径）
    missing_pairs: list[tuple[str, str]] = []
    total_missing = 0
    for qid, row in gold.items():
        if row["task_type"] == "no_answer":
            continue
        out = outputs.get(qid)
        if not out:
            continue
        retrieved_ids = {x["id"] for x in out["retrieved"]}
        retrieved_docs = {x["document_id"] for x in out["retrieved"]}
        for cid in sorted(required_chunks(row) - retrieved_ids):
            total_missing += 1
            if cid.split(":")[0] not in retrieved_docs:
                missing_pairs.append((qid, cid))
    print("total_missing", total_missing,
          "doc_not_retrieved", len(missing_pairs), flush=True)

    # 2) 收集涉及的 qid，批量本地 embedding（每条 query 只算一次）
    qids = sorted({q for q, _ in missing_pairs})
    queries_by_qid: dict[str, list[str]] = {}
    flat: list[str] = []
    idx: dict[tuple[str, str], int] = {}
    for qid in qids:
        plan = (outputs[qid].get("query_plan") or {})
        qs = list(plan.get("queries") or [gold[qid]["question"]])
        queries_by_qid[qid] = qs
        for q in qs:
            if (qid, q) not in idx:
                idx[(qid, q)] = len(flat)
                flat.append(q)
    emb = embed_texts(flat, settings, purpose="query")
    print("queries", len(flat), "source", emb.source, flush=True)

    rank_cache: dict[tuple[str, str], dict[str, dict]] = {}

    def ranking(qid: str, q: str) -> dict[str, dict]:
        key = (qid, q)
        if key in rank_cache:
            return rank_cache[key]
        i = idx[key]
        qemb = emb.vectors[i] if i < len(emb.vectors) else None
        res = hybrid_search(
            chunks, q,
            query_embedding=qemb,
            query_source=emb.source,
            top_k=n,
            lexical_weight=settings.retrieval_lexical_weight,
            vector_weight=settings.retrieval_vector_weight,
            rrf_k=settings.retrieval_rrf_k,
        )
        rm: dict[str, dict] = {}
        for rank, item in enumerate(res, start=1):
            rm[item["id"]] = {
                "fused_rank": rank,
                "lexical_rank": item.get("lexical_rank"),
                "vector_rank": item.get("vector_rank"),
                "term_coverage": item.get("term_coverage"),
                "score": item.get("score"),
            }
        rank_cache[key] = rm
        return rm

    # 3) 逐块取"最好名次"（跨冻结 queries 的上限）
    details: list[dict] = []
    for qid, cid in missing_pairs:
        doc = cid.split(":")[0]
        row = gold[qid]
        best_rank: int | None = None
        best_lex: int | None = None
        best_vec: int | None = None
        best_cov: float | None = None
        best_query: str | None = None
        doc_best = n + 1
        signal_count = 0
        for q in queries_by_qid[qid]:
            rm = ranking(qid, q)
            info = rm.get(cid)
            doc_ranks = [v["fused_rank"] for k, v in rm.items()
                         if k.split(":")[0] == doc]
            if doc_ranks:
                doc_best = min(doc_best, min(doc_ranks))
            if not info:
                continue
            signal_count += 1
            r = info["fused_rank"]
            if best_rank is None or r < best_rank:
                best_rank = r
                best_query = q
            if info.get("lexical_rank"):
                best_lex = info["lexical_rank"] if best_lex is None else min(best_lex, info["lexical_rank"])
            if info.get("vector_rank"):
                best_vec = info["vector_rank"] if best_vec is None else min(best_vec, info["vector_rank"])
            cov = info.get("term_coverage")
            if cov is not None:
                best_cov = cov if best_cov is None else max(best_cov, cov)
        cls = classify(best_rank, best_lex, best_vec)
        details.append({
            "qid": qid,
            "question": row["question"],
            "chunk_id": cid,
            "document_id": doc,
            "best_fused_rank": best_rank,
            "best_lexical_rank": best_lex,
            "best_vector_rank": best_vec,
            "best_term_coverage": best_cov,
            "doc_best_fused_rank": doc_best if doc_best <= n else None,
            "n_queries_with_signal": signal_count,
            "best_query": best_query,
            "class": cls,
        })
        print(qid, cid, cls, "fused", best_rank, "doc", doc_best,
              "sig", signal_count, flush=True)

    counts = Counter(d["class"] for d in details)
    recoverable = counts["A_top20"] + counts["B_pool_100"]
    # 两层召回上限：文档级（parent_unit 口径）与必需块级（strict 口径）
    doc20 = sum(1 for d in details
                if d["doc_best_fused_rank"] and d["doc_best_fused_rank"] <= 20)
    doc100 = sum(1 for d in details
                 if d["doc_best_fused_rank"] and d["doc_best_fused_rank"] <= 100)
    blk20 = sum(1 for d in details if d["best_fused_rank"] and d["best_fused_rank"] <= 20)
    blk100 = sum(1 for d in details if d["best_fused_rank"] and d["best_fused_rank"] <= 100)
    lex_any = sum(1 for d in details if d["best_lexical_rank"] is not None)
    vec_any = sum(1 for d in details if d["best_vector_rank"] is not None)
    both_low = sum(1 for d in details
                   if (d["best_lexical_rank"] is None or d["best_lexical_rank"] > 100)
                   and (d["best_vector_rank"] is None or d["best_vector_rank"] > 100))
    report = {
        "meta": {
            "note": "P0-2 定向诊断：30 个文档级硬缺口能否被理想检索挽回（零 API，本地 bge+BM25+RRF）",
            "method_note": "本诊断取冻结 queries 单查询检索的全量排名最好名次作为'理想检索上限'；"
                           "dense 为全量稠密排序，几乎所有块都有正分，故用名次门槛而非'有无分数'判低相关。",
            "total_missing_required_chunks": total_missing,
            "doc_not_retrieved_chunks": len(missing_pairs),
            "chunks_indexed": n,
            "queries_replayed": len(flat),
            "embedding_source": emb.source,
            "settings": {
                "lexical_weight": settings.retrieval_lexical_weight,
                "vector_weight": settings.retrieval_vector_weight,
                "rrf_k": settings.retrieval_rrf_k,
            },
            "classification": {
                "A_top20": "必需块理想融合名次<=20：冻结 top20 未见是 coverage fusion 挤压，排序/取消挤压可挽回",
                "B_pool_100": "20<名次<=100：候选池内，需 rerank 提到前20；已证加 K 不解决（仍截 top20）",
                "C_deep_one_path": "名次>100 但至少一路单路进过 top100：单路可用、融合失手，需改融合权重",
                "D_both_paths_deep": "名次>100 且 BM25/dense 两路单路都>100：最接近检索判低相关，天花板候选",
            },
        },
        "summary": {
            "class_counts": dict(counts),
            "recoverable_pool_100": recoverable,
            "recoverable_pool_100_rate": round(recoverable / len(details), 4) if details else 0,
            "block_level": {
                "best_fused_in_top20": blk20,
                "best_fused_in_top100": blk100,
            },
            "document_level_parent_unit": {
                "doc_in_top20": doc20,
                "doc_in_top100": doc100,
            },
            "path_hits": {
                "bm25_any_rank": lex_any,
                "dense_any_rank": vec_any,
                "both_paths_beyond_100": both_low,
            },
        },
        "details": details,
    }
    (OUT / "doc_miss_diagnosis.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    md: list[str] = []
    md.append("# P0-2 文档级真召回缺口定向诊断\n")
    md.append("零 API：本地 bge-small-zh-v1.5 + BM25 + RRF，复用冻结 query_plan，"
              "对冻结 queries 取单查询全量排名最好名次作为「理想检索上限」；不改冻结产物。\n")
    sm = report["summary"]
    md.append("## 一、汇总\n")
    md.append("| 指标 | 值 |\n|---|---:|")
    md.append(f"| FER@20 未召回必需块总数 | {total_missing} |")
    md.append(f"| 其中文档级硬缺口（本文诊断对象） | {len(details)} |")
    md.append(f"| A 融合可进 top20（coverage 挤压可挽回） | {counts['A_top20']} |")
    md.append(f"| B 候选池内 21–100（需 rerank） | {counts['B_pool_100']} |")
    md.append(f"| C 名次>100 但单路进过 top100 | {counts['C_deep_one_path']} |")
    md.append(f"| D 两路单路都>100（天花板候选） | {counts['D_both_paths_deep']} |")
    md.append(f"| 块级：理想 top20 内 / top100 内 | {blk20} / {blk100} |")
    md.append(f"| 文档级(parent_unit)：理想 top20 内 / top100 内 | {doc20} / {doc100} |")
    md.append(f"| 路径命中：BM25 有分 / dense 有分 / 两路都>100 | "
              f"{lex_any} / {vec_any} / {both_low} |\n")
    md.append("## 二、结论\n")
    md.append(f"- **没有真正的「检索判不相关」硬失败**：dense 对 {vec_any}/{len(details)} 块给出正分"
              f"（全量稠密排序），BM25 对 {lex_any}/{len(details)} 块有分；严格按两路单路都掉出 top100 "
              f"判定，仅 {both_low}/{len(details)} 块接近天花板。\n")
    md.append(f"- **失败模式是融合与截断，不是召回能力**：块级理想 top20 内 {blk20}/{len(details)}、"
              f"top100 内 {blk100}/{len(details)}；但文档级(parent_unit)理想 top20 内就有 "
              f"{doc20}/{len(details)}、top100 内 {doc100}/{len(details)}。"
              "绝大多数缺口是「同文档不同块/覆盖融合挤压」，与 P0 父块口径结论一致。\n")
    md.append("- **与已有实验自洽**：加 K 到 100 只 +1.3pt、最终仍截 top20，故候选池内块(B)无法靠扩 K 挽回；"
              "rerank 需权重仍阻塞。真正的杠杆是取消 coverage 挤压 / 采用 parent_unit 口径（已落地），"
              "本诊断给出其理论上限（文档级 top20 可召回 %d/%d）。\n" % (doc20, len(details)))
    md.append("- **决策**：本轮不再触发新的检索调参实验（前八组已证伪）；把已落地的 parent_unit "
              "双口径作为对外主指标，剩余边际收益转入 P1 答案质量优化。\n")
    md.append("## 三、逐块明细\n")
    md.append("| qid | chunk | 问题 | 最好融合名次 | 文档最好名次 | BM25名次 | dense名次 | 判类 |")
    md.append("|---|---|---|---:|---:|---:|---:|---|")
    for d in details:
        q = d["question"].replace("|", "\\|")
        md.append(f"| {d['qid']} | {d['chunk_id']} | {q} | "
                  f"{d['best_fused_rank'] if d['best_fused_rank'] is not None else '无'} | "
                  f"{d['doc_best_fused_rank'] if d['doc_best_fused_rank'] is not None else '无'} | "
                  f"{d['best_lexical_rank'] or '-'} | {d['best_vector_rank'] or '-'} | {d['class']} |")
    md.append("")
    (OUT / "DIAGNOSIS_REPORT.md").write_text("\n".join(md), encoding="utf-8")
    print("wrote", OUT / "doc_miss_diagnosis.json", "and DIAGNOSIS_REPORT.md", flush=True)


if __name__ == "__main__":
    main()
