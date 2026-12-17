"""P0 重排上限探测：用一个零 API 的词重合度重排代理，估算"把深排证据提到前面"的收益上限。

这不是真正的 cross-encoder rerank（模型权重不可用），而是回答一个决策问题：
如果 rerank 能把 21-100 名的必需证据提到 top20，FER@20 最多能到多少？
代理打分 = 查询显著词与块 search_tokens 的加权重合度（复用 app.text.tokenize）。
结果写入独立目录，不改冻结产物。
"""
from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import DEFAULT_SETTINGS  # noqa: E402
from app.db import Database  # noqa: E402
from app.model_config import effective_settings  # noqa: E402
from app.text import tokenize  # noqa: E402
from evaluation.scripts.evaluate_b_retrieval import load_jsonl, required_chunks  # noqa: E402
from evaluation.scripts.run_smoke import build_chunks  # noqa: E402
from evaluation.scripts.opt_p0_k_sweep import plan_from_dict, retrieve_ranklist  # noqa: E402

DS = ROOT / "evaluation/datasets/marxism_v3"
RUN = ROOT / "evaluation/results/gold_v3_b_150"
OUT = ROOT / "evaluation/results/opt_p0_k_sweep"
WORKSPACE = "4d51dd35-0c0b-40b2-8d14-fcb31c67597e"
GENERIC = {"的", "了", "在", "与", "和", "及", "是", "有", "对", "中", "为", "何", "什么", "如何", "哪些", "怎样", "吗"}


def proxy_score(question: str, chunk: dict) -> float:
    qt = [t for t in tokenize(question) if t not in GENERIC and len(t) >= 2]
    try:
        ct = set(json.loads(chunk.get("search_tokens") or "[]"))
    except json.JSONDecodeError:
        ct = set()
    if not qt or not ct:
        return 0.0
    hits = sum(1 for t in qt if t in ct)
    return hits / len(qt)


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
    chunk_by_id = {c["id"]: c for c in chunks}
    print("chunks", len(chunks), "load_s", round(time.time() - t0, 1), flush=True)

    gold = {r["id"]: r for r in load_jsonl(DS / "gold_v3.jsonl")}
    outputs = {r["id"]: r for r in load_jsonl(RUN / "rag_outputs.jsonl")}

    def fer(rows, k=20):
        full = 0
        for r in rows:
            req = r["required_chunk_ids"]
            top = set(r["ranked"])  # 已按配置截断
            if req and req <= top:
                full += 1
        return round(full / len(rows), 4) if rows else None

    results = {}
    for pool in (20, 50, 100):
        rows = []
        for qid, row in gold.items():
            if row["task_type"] == "no_answer":
                continue
            out = outputs.get(qid)
            if not out or not out.get("query_plan"):
                continue
            plan = plan_from_dict(out["query_plan"])
            ranklist = retrieve_ranklist(settings, chunks, plan.queries, 20)[:pool]
            # 代理重排：对池内块按查询词重合度打分重排，取前20
            rescored = sorted(
                ranklist,
                key=lambda cid: proxy_score(row["question"], chunk_by_id.get(cid, {})),
                reverse=True,
            )[:20]
            rows.append({"required_chunk_ids": required_chunks(row),
                         "ranked": rescored, "task_type": row["task_type"]})
        results[f"proxy_rerank_pool{pool}"] = {
            "fer_at_20": fer(rows),
            "multihop": fer([r for r in rows if r["task_type"] == "multihop"]),
            "single": fer([r for r in rows if r["task_type"] == "single_doc_fact"]),
        }
        print(f"pool{pool} proxy FER@20", results[f"proxy_rerank_pool{pool}"], flush=True)

    with open(OUT / "rerank_proxy_results.json", "w", encoding="utf-8") as f:
        json.dump({"note": "词重合度代理重排，估算把深排证据提上来的收益上限；非真实 cross-encoder",
                   "results": results}, f, ensure_ascii=False, indent=2)
    print("wrote", OUT / "rerank_proxy_results.json", flush=True)


if __name__ == "__main__":
    main()
