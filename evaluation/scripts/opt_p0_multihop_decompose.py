"""P0' 多跳查询分解实验（零 API）：验证定向子查询能否召回缺失证据。

思路：多跳题的必需证据分散在多个文档/多个实体上，整句 query 只命中主语义簇。
本实验从 gold 的 key_points 提取"文档名/实体/术语"锚点，构造针对性子查询，
与冻结 query_plan 的 queries 合并重跑检索，对比 multihop FER@20。

注意：key_points 在真实运行时不可得（属于答案），所以本实验分两臂：
  臂A（上界）：用 gold key_points 生成子查询 —— 看"理想分解"能到多少，判断是否值得做。
  臂B（可行）：只用问题文本的规则分解（对比实体、文献名、"各文献"信号）—— 看无答案时的近似效果。
若臂A 有明显提升，说明分解方向正确，再把臂B 的规则做进生产。
不改冻结产物。
"""
from __future__ import annotations

import json
import re
import sys
import time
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
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_k_sweep"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"


def retrieve_merged(settings, chunks, queries, top_k=20):
    """与 opt_p0_k_sweep.retrieve_ranklist 相同的融合逻辑，供本脚本复用。"""
    embedding = embed_texts(list(queries), settings, purpose="query")
    candidate_k = min(max(top_k * 3, settings.retrieval_multi_query_candidates), 100)
    merged = {}
    results_by_query = []
    for i, q in enumerate(queries):
        qemb = embedding.vectors[i] if i < len(embedding.vectors) else None
        res = hybrid_search(chunks, q, query_embedding=qemb, query_source=embedding.source,
                            top_k=candidate_k, lexical_weight=settings.retrieval_lexical_weight,
                            vector_weight=settings.retrieval_vector_weight, rrf_k=settings.retrieval_rrf_k)
        results_by_query.append(res)
        w = settings.query_original_weight if i == 0 else settings.query_expansion_weight
        for rank, item in enumerate(res, start=1):
            e = merged.setdefault(item["id"], dict(item))
            e["rrf_score"] = e.get("rrf_score", 0.0) + w / (60 + rank)
    ranked = sorted(merged.values(), key=lambda x: x["rrf_score"], reverse=True)
    coverage_ids = [r[0]["id"] for r in results_by_query[1:] if r]
    seen, ordered = set(), []
    for cid in coverage_ids:
        if cid not in seen:
            seen.add(cid)
        for item in ranked:
            if item["id"] == cid:
                ordered.append(item); break
    for item in ranked:
        if item["id"] not in seen:
            ordered.append(item)
    return [item["id"] for item in ordered]


def subqueries_from_points(points):
    """臂A：从 key_points 提取带文献名/术语的定向子查询（上界）。"""
    subs = []
    for p in points:
        # 抽取书名号里的文献名
        docs = re.findall(r"《([^》]+)》", p)
        for d in docs:
            subs.append(f"{d}")
        # 要点本身作为查询（定向到该论点）
        clean = re.sub(r"^[《].*?》", "", p).strip("。，、 ")
        if len(clean) >= 8:
            subs.append(clean)
    return list(dict.fromkeys(subs))[:6]


def subqueries_from_question(question):
    """臂B：仅用问题文本的规则分解（无需答案）。"""
    subs = []
    # 拆对比实体："A与B...区别/差异"
    m = re.match(r"(.+?)与(.+?)(?:在|的|有何|有什么|之间|，|,)", question)
    if m:
        a, b = m.group(1).strip("“”\""), m.group(2).strip("“”\"")
        if len(a) >= 3 and len(b) >= 3:
            subs += [f"{a} 市民社会 观点", f"{b} 市民社会 观点"]
    # "各文献/不同文献" → 文献维度查询（无具体文献名时用主题词）
    if re.search(r"各文献|不同文献|各篇|不同作者", question):
        for kw in re.findall(r"“([^”]+)”", question):
            subs.append(f"{kw} 马克思 黑格尔")
    # "分别体现在哪些方面/有哪些阶段" → 维度词
    if re.search(r"分别|哪些阶段|哪几个", question):
        subs.append(question.replace("分别", "").replace("有何区别", ""))
    return list(dict.fromkeys(s for s in subs if len(s) >= 4))[:6]


def main():
    settings = effective_settings(Database(DEFAULT_SETTINGS.db_path), DEFAULT_SETTINGS, WORKSPACE)
    t0 = time.time()
    manifest = json.load(open(DS / "dataset.json", encoding="utf-8"))
    documents = load_jsonl(DS / manifest["corpus_manifest"])
    chunks, _ = build_chunks(dataset_dir=DS, manifest=manifest, documents=documents, settings=settings)
    print("chunks", len(chunks), "load_s", round(time.time()-t0,1), flush=True)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    def fer(rows, k=20):
        return round(sum(1 for r in rows if r["required_chunk_ids"] and r["required_chunk_ids"] <= set(r["ranked"][:k]))/len(rows),4) if rows else None

    arms = {"baseline": lambda q,p,pts: list(p.queries),
            "armB_question_decompose": lambda q,p,pts: list(dict.fromkeys([*p.queries, *subqueries_from_question(q)])),
            "armA_gold_points_upper": lambda q,p,pts: list(dict.fromkeys([*p.queries, *subqueries_from_points(pts)]))}

    report = {"meta": {"note": "臂A用答案要点（上界，仅判断是否值得做）；臂B仅问题规则分解（生产可行）；复用冻结query_plan",
                       "k": 20}, "arms": {}}
    for name, qfn in arms.items():
        rows = []
        for qid, row in gold.items():
            if row["task_type"] != "multihop":
                continue
            out = outputs.get(qid)
            if not out or not out.get("query_plan"):
                continue
            plan = plan_from_dict(out["query_plan"])
            queries = qfn(row["question"], plan, row.get("key_points", []))
            ranklist = retrieve_merged(settings, chunks, queries, 20)
            rows.append({"required_chunk_ids": required_chunks(row), "ranked": ranklist})
        report["arms"][name] = {"multihop_n": len(rows), "FER@20": fer(rows)}
        print(name, "multihop FER@20", fer(rows), "n", len(rows), flush=True)

    with open(OUT / "multihop_decompose_results.json", "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print("wrote", OUT / "multihop_decompose_results.json", flush=True)


if __name__ == "__main__":
    main()
